"""提供提问示例和单轮摄影问答。"""

# 限制模型调用的总耗时。
import asyncio

# 把预报字典序列化成模型可读的 JSON 文本。
import json

# 按北京时间校验快照和场次。
from datetime import datetime

# 统计本次问答的实际耗时。
from time import perf_counter

# 注册路由、读取应用状态并返回 HTTP 错误。
from fastapi import APIRouter, HTTPException, Request

# 声明接口会分次发送响应体。
from fastapi.responses import StreamingResponse

# 复用异步模型客户端，区分超时、限流和其他调用错误。
from openai import APIError, APITimeoutError, AsyncOpenAI, RateLimitError

# 启动时校验整个提问示例列表。
from pydantic import TypeAdapter

# sse 编码单条事件，event_stream 将异步生成器包装成 HTTP 响应。
from app.api.streaming import event_stream, sse

# 读取服务端文件根目录和模型配置。
from app.core.config import ROOT, settings

# 根据页面提交的快照 ID 查询数据库。
from app.db import snapshots

# 统一使用北京时间判断场次是否过期。
from app.domain.astronomy import TZ

# 检查评分算法版本，并在云层数据缺失时保留空值。
from app.domain.forecast import VERSION, Layers

# 把地点键转换为模型可读的地名。
from app.domain.places import LABELS

# 定义用户提问和推荐问题的数据结构。
from app.schemas.chat import Question, QuestionExample

router = APIRouter()

# 服务启动时读取一次固定规则，每次提问时再单独传入用户问题。
SYSTEM_PROMPT = (ROOT / "data/chat_system_prompt.txt").read_text(encoding="utf-8").strip()

# 按配置顺序返回完整题库，客户端固定展示前三条，其余问题在本地换批。
_examples = TypeAdapter(list[QuestionExample]).validate_json(
    (ROOT / "data/chat_examples.json").read_bytes()
)


# 所有地点和场次共用同一份题库。
@router.get("/chat/examples")
async def chat_examples() -> list[QuestionExample]:
    return _examples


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


# 在发送响应头之前校验请求和快照，保留普通 HTTP 错误提示。
@router.post("/chat", response_class=StreamingResponse)
async def chat(body: Question, request: Request) -> StreamingResponse:
    # 从 lifespan 取出共享客户端，下面每个请求都会创建独立的响应流。
    client: AsyncOpenAI | None = request.app.state.model_client
    if client is None:
        raise HTTPException(503, "拍摄助手尚未配置模型密钥")

    started = perf_counter()
    # 在开始推流前查回同一份预报，避免客户端切换城市后引用错误数据。
    context = await forecast_context(body)
    forecast = json.dumps(context, ensure_ascii=False)

    # 增量只用于预览，模型正常结束后再发送可写入历史的完整回答。
    async def stream():
        # parts 保存原始片段，先拼接再分行，避免把片段边界误当成段落。
        parts = []
        # 未返回用量时保留 None，不能当成用了 0 个 Token。
        tokens = None
        # 只有上游明确返回 stop 才算完成，网络断开也可能导致迭代结束。
        finished = False
        try:
            # 从建立连接到接收完最后一块，一共最多等待 20 秒。
            async with asyncio.timeout(20):
                response = await client.chat.completions.create(
                    model=settings.deepseek_model,
                    # 依次传入固定规则、本次预报和用户原话。
                    messages=[
                        {"role": "system", "content": SYSTEM_PROMPT},
                        {"role": "system", "content": f"当前页面预报（北京时间）：{forecast}"},
                        {"role": "user", "content": body.question},
                    ],
                    # 限制一次生成的 Token 数量，防止回答过长。
                    max_tokens=1024,
                    # 让 SDK 返回异步迭代器，模型每生成一段就可以读取。
                    stream=True,
                    # 要求上游在流结束前补充本轮 Token 用量。
                    stream_options={"include_usage": True},
                )
                # 客户端断开时让取消信号向上传播，退出上下文关闭模型响应流。
                async with response:
                    async for chunk in response:
                        # 用量可能在最后一个没有正文的分块里单独返回。
                        if chunk.usage:
                            tokens = chunk.usage.total_tokens
                        if not chunk.choices:
                            continue
                        # 只取第一条候选的新增正文，跳过只有角色或结束标记的空片段。
                        choice = chunk.choices[0]
                        text = choice.delta.content
                        if text:
                            parts.append(text)
                            # 立刻发送新增文字，前端将它追加到临时回答。
                            yield sse({"delta": text})
                        # 记录结束原因后继续迭代，以免漏掉最后的用量信息。
                        if choice.finish_reason:
                            finished = choice.finish_reason == "stop"
        # 响应头已发出，使用错误事件通知页面恢复草稿。
        except (TimeoutError, APITimeoutError):
            yield sse({"error": "回答超时，请重试"})
            return
        except RateLimitError:
            yield sse({"error": "拍摄助手繁忙，请稍后重试"})
            return
        except APIError:
            yield sse({"error": "模型服务暂时不可用，请稍后重试"})
            return

        lines = [line.strip() for line in "".join(parts).splitlines() if line.strip()]
        if not finished or not lines:
            yield sse({"error": "未收到完整回答，请重试"})
            return

        # 最终事件保留完整回答及元数据，前端只保存这一条。
        elapsed = round((perf_counter() - started) * 1000)
        yield sse(
            {
                "answer": lines,
                "mode": settings.deepseek_model,
                "elapsed_ms": elapsed,
                "tokens": tokens,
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
        )

    # 交给 StreamingResponse 逐次迭代，避免等模型全部生成完才返回。
    return event_stream(stream())
