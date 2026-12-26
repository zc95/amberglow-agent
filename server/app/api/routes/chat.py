"""提供提问示例和多轮摄影问答。"""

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

# 标注模型支持的消息角色及其内容类型。
from openai.types.chat import ChatCompletionMessageParam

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
from app.schemas.chat import EventRef, Question, QuestionExample, ShootingMemory

# 使用独立的提取提示词，主模型仍然负责流式回答。
from app.services.chat_memory import extract_changes, merge_memory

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


# 近期原话和摘要使用相同的范围判断，避免切换快照、早晚或预报模式后串用。
def same_scene(ref: EventRef, body: Question) -> bool:
    return (
        ref.snapshot_id == body.snapshot_id
        and ref.day == body.day
        and ref.period == body.period
        and (ref.forecast_model or "ECMWF") == (body.forecast_model or "ECMWF")
    )


# 为本次请求组装独立的对话窗口。共享客户端只复用连接，不保存用户的聊天内容。
def build_messages(
    body: Question, context: dict, memory: ShootingMemory, forgotten: bool
) -> list[ChatCompletionMessageParam]:
    # 先放系统规则和本次查询到的业务数据，避免反复传入旧预报。
    forecast = json.dumps(context, ensure_ascii=False)
    messages: list[ChatCompletionMessageParam] = [
        {"role": "system", "content": SYSTEM_PROMPT},
        {"role": "system", "content": f"当前页面预报（北京时间）：{forecast}"},
    ]

    # 历史来自浏览器，后端再次核对范围。快照已确定地点，旧请求缺省模式为 ECMWF。
    awaiting_reply = False
    for turn in body.history:
        # 遗忘当轮就停用旧原话，后续请求由浏览器从新的起点取历史。
        if forgotten or not same_scene(turn, body):
            continue

        # 服务端指定角色。保留一问一答的顺序，模型才能把追问关联到之前给出的选项。
        messages.append({"role": "user", "content": turn.question})
        messages.append({"role": "assistant", "content": turn.answer})

        # 每轮覆盖一次，只有最后一轮有效问答能留下待补充的问题。
        awaiting_reply = turn.clarification

    if awaiting_reply:
        # 只增加固定提示，浏览器传回的问句仍然保留在 assistant 消息里。
        messages.append(
            {"role": "system", "content": "上一轮在等待用户补充，请区分补答、改口和换题。"}
        )

    # 摘要来自浏览器和模型，只能按用户数据传入，不能升级为系统指令。
    facts = memory.model_dump(exclude_none=True)
    if facts:
        summary = json.dumps(facts, ensure_ascii=False)
        messages.append({"role": "user", "content": f"本场拍摄条件摘要：{summary}"})
    if forgotten:
        messages.append(
            {"role": "system", "content": "指定条件已从摘要移除。原聊天记录仍在浏览器中。"}
        )

    # 最后一条始终是当前要回答的问题。
    messages.append({"role": "user", "content": body.question})
    return messages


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
    # 新会话、旧版请求和其他场次的摘要都从空记忆开始。
    previous = ShootingMemory()
    if body.memory and same_scene(body.memory, body):
        previous = body.memory.facts

    # 增量只用于预览，模型正常结束后再发送可写入历史的完整回答。
    async def stream():
        # 每轮完成时就保存摘要，因此第一条原话滑出三轮窗口时，条件已经留下。
        memory, forgotten = previous, False
        memory_tokens = None
        memory_failed = False
        try:
            changes, memory_tokens = await extract_changes(client, previous, body.question)
            memory, forgotten = merge_memory(previous, changes)
        except (TimeoutError, APIError, ValueError):
            # 提取失败保留上次摘要。不能在未执行删除的情况下对用户声称已遗忘。
            if any(word in body.question for word in ("忘", "删除", "清除", "别记", "不要记")):
                yield sse({"error": "记忆未更新，请重试或使用清空对话。"})
                return
            memory_failed = True

        messages = build_messages(body, context, memory, forgotten)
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
                    messages=messages,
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
                            if memory_tokens is not None:
                                tokens = chunk.usage.total_tokens + memory_tokens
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

        # 空行区分 Markdown 段落，行首缩进决定列表层级。只在判断空回答时去掉空白。
        text = "".join(parts)
        if not finished or not text.strip():
            yield sse({"error": "未收到完整回答，请重试"})
            return

        # 用提示词约定的自然语言开头识别澄清，避免把普通回答末尾的问号误判为追问。
        # 只判断完整正文，因为开头几个字可能被拆成多条 delta。
        clarification = text.lstrip().startswith(("想确认一下：", "想确认一下:"))

        # 最终事件保留完整回答及元数据，前端只保存这一条。
        elapsed = round((perf_counter() - started) * 1000)
        yield sse(
            {
                "answer": text.splitlines(),
                "clarification": clarification,
                "memory": memory.model_dump(exclude_none=True),
                "reset_history": forgotten,
                "mode": settings.deepseek_model,
                "elapsed_ms": elapsed,
                "tokens": tokens,
                "trace": [
                    {
                        "step": "记忆未更新"
                        if memory_failed
                        else ("确认拍摄条件" if clarification else "结合预报回答"),
                        "detail": f"{context['地点']} · {context['场次']} · {context['模式']}",
                        "ms": elapsed,
                        "warning": memory_failed,
                    }
                ],
                "steps": [],
                "card": None,
            }
        )

    # 交给 StreamingResponse 逐次迭代，避免等模型全部生成完才返回。
    return event_stream(stream())
