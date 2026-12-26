"""提供提问示例和单轮摄影问答。"""

import asyncio
import json
from datetime import datetime
from time import perf_counter

from fastapi import APIRouter, HTTPException, Request, Response
from openai import APIError, APITimeoutError, AsyncOpenAI, RateLimitError
from pydantic import TypeAdapter

from app.core.config import ROOT, settings
from app.db import snapshots
from app.domain.astronomy import TZ, Period
from app.domain.forecast import VERSION, Layers
from app.domain.places import LABELS
from app.schemas.chat import Question, QuestionExample
from app.schemas.forecast import City

router = APIRouter()

# 服务启动时读取一次固定规则，每次提问时再单独传入用户问题。
SYSTEM_PROMPT = (ROOT / "data/chat_system_prompt.txt").read_text(encoding="utf-8").strip()

# 按配置顺序返回完整题库，客户端固定展示前三条，其余问题在本地换批。
_templates = TypeAdapter(list[QuestionExample]).validate_json(
    (ROOT / "data/chat_examples.json").read_bytes()
)


# 按当前地点和早晚时段填充提问示例。
@router.get("/chat/examples")
async def chat_examples(city: City, period: Period) -> list[QuestionExample]:
    """city 使用预报地点键，period 指定朝霞或晚霞。区县只展示末级名称。"""
    name = LABELS[city].split("·")[-1]
    label = "朝霞" if period == "morning" else "晚霞"
    # 每次生成独立结果，避免不同城市共用同一份已替换的文案。
    return [
        QuestionExample(
            topic=item.topic,
            label=item.label,
            question=item.question.format(city=name, period=label),
        )
        for item in _templates
    ]


# 按页面引用查回同一份快照，只提取当前场次和模式的拍摄信息。
async def forecast_context(body: Question) -> dict:
    snap = await snapshots.by_id(str(body.snapshot_id))
    now = datetime.now(TZ)
    # 与地图共用同一天、同一算法版本的判断，避免悄悄切换到新版预报。
    if (
        not snap
        or not snap.events
        or snap.events[0].day != now.date()
        or snap.events[0].version != VERSION
        or snap.city not in LABELS
    ):
        raise HTTPException(404, "预报已过期，请刷新预报。")

    event = next((e for e in snap.events if e.day == body.day and e.period == body.period), None)
    if event is None or event.end <= now:
        raise HTTPException(422, "该场次不存在或已结束，请重新选择。")

    # 与前端保持一致，旧请求缺少模式时沿用 ECMWF。
    source = body.forecast_model or "ECMWF"
    outlook = event.outlooks[source]
    layers = event.models.get(source, Layers())
    index = outlook.vividness_index
    visibility = event.surface.visibility_m
    sight = None
    if visibility is not None:
        sight = f"{visibility:.0f} m" if visibility < 1000 else f"{visibility / 1000:.1f} km"
    morning = event.period == "morning"
    return {
        "地点": LABELS[snap.city],
        "场次": f"{event.day} {'朝霞' if morning else '晚霞'}",
        "模式": source,
        "快照获取时间": snap.fetched_at.astimezone(TZ).strftime("%Y-%m-%d %H:%M"),
        "日出" if morning else "日落": event.solar.strftime("%H:%M"),
        "太阳方位角(度)": event.bearing,
        "参考拍摄时段": f"{event.start:%H:%M}–{event.end:%H:%M}",
        # 0.000 是有效预报，只有 None 才代表缺测。
        "鲜艳度": f"{index:.3f}" if index is not None else None,
        "鲜艳度等级": outlook.vividness_short,
        "拍摄建议": outlook.shooting.summary,
        "气象预报时刻": event.valid_at.strftime("%H:%M"),
        "低云(%)": layers.low,
        "中云(%)": layers.mid,
        "高云(%)": layers.high,
        "风速(m/s)": f"{layers.wind:.1f}" if layers.wind is not None else None,
        "能见度": sight,
        "气溶胶AOD": f"{event.aod:.2f}" if event.aod is not None else None,
    }


# 复用应用启动时创建的客户端，回答单个问题并返回一条完整的 SSE 事件。
@router.post("/chat", response_class=Response)
async def chat(body: Question, request: Request) -> Response:
    client: AsyncOpenAI | None = request.app.state.model_client
    if client is None:
        raise HTTPException(503, "拍摄助手尚未配置模型密钥")

    started = perf_counter()
    context = await forecast_context(body)
    forecast = json.dumps(context, ensure_ascii=False)
    try:
        # 限制整次调用的等待时间，包括建立连接和接收回答。
        async with asyncio.timeout(20):
            completion = await client.chat.completions.create(
                model=settings.deepseek_model,
                # 固定规则、服务端查到的预报和用户原话分别传入。
                messages=[
                    {"role": "system", "content": SYSTEM_PROMPT},
                    {"role": "system", "content": f"当前页面预报（北京时间）：{forecast}"},
                    {"role": "user", "content": body.question},
                ],
                max_tokens=1024,
                stream=False,
            )
    # 在发送 SSE 前处理错误，前端可以读取 HTTP 状态和 detail 并恢复草稿。
    except (TimeoutError, APITimeoutError):
        raise HTTPException(504, "回答超时，请重试") from None
    except RateLimitError:
        raise HTTPException(429, "拍摄助手繁忙，请稍后重试") from None
    except APIError:
        raise HTTPException(502, "模型服务暂时不可用，请稍后重试") from None

    # 只读取第一条候选回答的正文，避免把空回答或截断的内容写入历史。
    choice = completion.choices[0] if completion.choices else None
    if not choice or choice.finish_reason != "stop" or not (choice.message.content or "").strip():
        raise HTTPException(502, "未收到完整回答，请重试")

    elapsed = round((perf_counter() - started) * 1000)
    result = {
        "answer": [line.strip() for line in choice.message.content.splitlines() if line.strip()],
        "mode": settings.deepseek_model,
        "elapsed_ms": elapsed,
        "tokens": completion.usage.total_tokens if completion.usage else None,
        "trace": [
            {
                "step": "结合预报回答",
                "detail": f"{context['地点']} · {context['场次']} · {context['模式']}",
                "ms": elapsed,
                "warning": False,
            }
        ],
        "steps": [],
        "card": None,
    }
    # 前端按空行拆分 SSE 事件。JSON 编码会转义正文中的换行符。
    return Response(
        content=f"data: {json.dumps(result, ensure_ascii=False)}\n\n",
        media_type="text/event-stream",
        headers={"Cache-Control": "no-store"},
    )
