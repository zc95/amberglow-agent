"""组装多轮对话并调用模型，不依赖 HTTP 或 SSE。"""

import json
from collections.abc import AsyncIterator
from dataclasses import dataclass
from datetime import datetime
from math import ceil
from time import perf_counter

import httpx
from openai import APIStatusError, APITimeoutError, AsyncOpenAI, OpenAIError
from openai.types.chat import (
    ChatCompletionMessageFunctionToolCallParam,
    ChatCompletionMessageParam,
    ChatCompletionToolParam,
    ParsedFunctionToolCall,
)

from app.core.config import ROOT, settings
from app.domain.astronomy import TZ
from app.domain.forecast import Snapshot
from app.domain.places import LABELS
from app.schemas.chat import ChatRequest, Turn
from app.services.memory import ChatMemory
from app.services.tools import TOOL_SCHEMAS, TOOLS, ToolContext, ToolResult, execute_tool

# 单次请求的应用预算。预留输出和消息格式、工具等开销，剩余空间再分给输入文本。
TOKEN_BUDGET = 4096
MAX_OUTPUT_TOKENS = 1024
# 同一天的早晚两场、两种模式可一次查完，避免单次请求无限扩展。
MAX_TOOL_CALLS = 4
# 最多执行两轮工具，最后一次模型请求只允许根据已有结果回答。
MAX_TOOL_ROUNDS = 2
RESERVED_TOKENS = 512

# 固定规则随应用加载一次，每次提问再补上当前页面的场次和城市。
SYSTEM_PROMPT = (ROOT / "data/chat_system.txt").read_text(encoding="utf-8").strip()


# 只在回答完整结束时交回记忆和用量，中断的回答不会覆盖浏览器中的记录。
@dataclass(frozen=True)
class Reply:
    text: str
    model: str
    tokens: int | None
    elapsed_ms: int
    memory: ChatMemory


class ModelError(Exception):
    """模型调用失败或回答不完整。只携带可以展示给用户的提示。"""


# 请求前粗估中英文文本长度。按 3 个 ASCII 字符或 1 个其他字符计 1 Token。
# 这只是裁剪历史的参考，实际用量以模型返回的 usage 为准。
def estimate_tokens(text: str) -> int:
    ascii_count = sum(char.isascii() for char in text)
    return ceil(ascii_count / 3) + (len(text) - ascii_count)


# 系统规则和本轮问题始终保留。历史从新到旧选，放不下时停止，避免跨过一轮接错话。
def select_history(history: list[Turn], remaining: int) -> list[Turn]:
    selected = []
    for turn in reversed(history):
        cost = estimate_tokens(turn.question) + estimate_tokens(turn.answer)
        if cost > remaining:
            break
        selected.append(turn)
        remaining -= cost

    # 模型仍按原来的先后顺序阅读问答。
    return selected[::-1]


# 每个请求单独构建消息列表。角色由后端指定，不接受浏览器自定义的系统消息。
async def build_messages(
    client: AsyncOpenAI,
    body: ChatRequest,
    snap: Snapshot,
    memory: ChatMemory,
    tool_messages: list[ChatCompletionMessageParam],
    tools: list[ChatCompletionToolParam],
) -> list[ChatCompletionMessageParam]:
    # 今天和页面选择可能不同。排除已结束的场次，避免用户问“今天”时又查已经过去的日出。
    now = datetime.now(TZ)
    today = "、".join(e.period for e in snap.events if e.day == now.date() and e.end > now)
    prompt = (
        f"{SYSTEM_PROMPT}\n北京时间今天是 {now.date()}，今日剩余场次为{today or '无'}。"
        f"当前城市为{LABELS[snap.city]}，"
        f"页面选择 {body.day} {body.period}，预报模式 {body.forecast_model}。"
    )
    messages: list[ChatCompletionMessageParam] = [{"role": "system", "content": prompt}]

    # 每次决策都扣除工具声明、调用参数和返回结果，剩余空间分给摘要和历史。
    remaining = TOKEN_BUDGET - MAX_OUTPUT_TOKENS - RESERVED_TOKENS
    remaining -= estimate_tokens(prompt) + estimate_tokens(body.question)
    # 只估算本轮实际开放的工具，避免尚未开放的声明过早挤掉历史。
    remaining -= estimate_tokens(json.dumps(tools, ensure_ascii=False))
    if tool_messages:
        remaining -= estimate_tokens(json.dumps(tool_messages, ensure_ascii=False))

    # 先试算旧摘要下还能放几轮。提取后摘要长度可能有变化，需要重新裁剪原话。
    context = memory.context()
    history = select_history(memory.history, remaining - estimate_tokens(context))
    await memory.compress_if_needed(client, len(history))
    if memory.updated:
        context = memory.context()
        history = select_history(memory.history, remaining - estimate_tokens(context))
    if context:
        # 浏览器可修改本地记忆，所以始终以 user 角色提供，不能拼进 system。
        messages.append({"role": "user", "content": context})
    for turn in history:
        messages.append({"role": "user", "content": turn.question.strip()})
        messages.append({"role": "assistant", "content": turn.answer})

    # 当前问题放在历史之后，本轮的工具调用之前。
    messages.append({"role": "user", "content": body.question.strip()})
    # 工具请求和所有对应的结果必须整体保留，不能混进历史滑动窗口。
    messages.extend(tool_messages)
    return messages


# 同一条 assistant 消息里可以提出多个调用。先核对整批，再执行，避免 ID 重复串错结果。
def validate_tool_calls(
    calls: list[ParsedFunctionToolCall],
    allowed: set[str],
    used_ids: set[str],
) -> list[ChatCompletionMessageFunctionToolCallParam]:
    if len(used_ids) + len(calls) > MAX_TOOL_CALLS:
        raise ModelError("一次最多调用四次工具，请缩小查询范围。")
    seen = used_ids.copy()
    requests: list[ChatCompletionMessageFunctionToolCallParam] = []
    for call in calls:
        if call.type != "function" or call.function.name not in allowed:
            raise ModelError("模型请求了本轮不可用的工具。")
        if not call.id or not call.id.strip() or call.id in seen:
            raise ModelError("工具调用标识缺失或重复，请重试。")
        seen.add(call.id)
        requests.append(
            {
                "id": call.id,
                "type": "function",
                "function": {"name": call.function.name, "arguments": call.function.arguments},
            }
        )
    return requests


# Agent Loop：将查询结果追加到消息中，再由模型判断继续查还是直接回答。
async def stream_reply(
    client: AsyncOpenAI, body: ChatRequest, snap: Snapshot
) -> AsyncIterator[str | ToolResult | Reply]:
    started = perf_counter()
    memory = ChatMemory(body)
    ctx = ToolContext(snap, memory)
    used_ids: set[str] = set()
    tool_messages: list[ChatCompletionMessageParam] = []
    tokens: int | None = 0
    try:
        for round_index in range(MAX_TOOL_ROUNDS + 1):
            # 先取候选再查周边。只允许首轮根据原始用户请求修改记忆，后续工具结果不能触发修改。
            allowed = {
                name
                for name, tool in TOOLS.items()
                if (not tool.needs_candidates or ctx.candidates)
                and (not tool.edits_memory or round_index == 0)
            }
            tools = [schema for schema in TOOL_SCHEMAS if schema["function"]["name"] in allowed]
            can_call = round_index < MAX_TOOL_ROUNDS and len(used_ids) < MAX_TOOL_CALLS
            async with client.chat.completions.stream(
                model=settings.deepseek_model,
                messages=await build_messages(client, body, snap, memory, tool_messages, tools),
                tools=tools,
                tool_choice="auto" if can_call else "none",
                max_tokens=MAX_OUTPUT_TOKENS,
                stream_options={"include_usage": True},
            ) as stream:
                # snapshot 是 SDK 累积的本次模型响应，包含跨分块拼好的工具参数。
                # 浏览器只接收正文增量。没有收到任何分块时，不能把空流当成成功。
                result = None
                async for event in stream:
                    if event.type == "chunk":
                        result = event.snapshot
                    elif event.type == "content.delta":
                        yield event.delta

            # 把本次提问涉及的每次模型请求都计入用量。
            if not result or not result.choices:
                raise ModelError("模型未返回结果，请重试。")
            tokens = (
                tokens + result.usage.total_tokens if result.usage and tokens is not None else None
            )
            answer = result.choices[0]
            message = answer.message
            if answer.finish_reason == "stop" and message.content and message.content.strip():
                yield Reply(
                    text=message.content,
                    model=result.model or settings.deepseek_model,
                    tokens=tokens + memory.tokens
                    if tokens is not None and memory.tokens is not None
                    else None,
                    elapsed_ms=round((perf_counter() - started) * 1000),
                    memory=memory,
                )
                return

            # 仅执行完整的工具调用。达到上限后，即使模型再次要求查数也不会执行。
            calls = message.tool_calls or []
            if not can_call or answer.finish_reason != "tool_calls" or not calls:
                raise ModelError("模型未返回完整回答，请重试。")
            # 只追加一条 assistant 消息，其中保留这次提出的全部调用。
            requests = validate_tool_calls(calls, allowed, used_ids)
            used_ids.update(call["id"] for call in requests)
            tool_messages.append({"role": "assistant", "tool_calls": requests})

            # 即将切断旧历史时，先保留还没来得及归档的其他条件。例如第一轮同时说了设备和经验，
            # 第二轮只想忘掉设备。传 0 表示将没有原话可用，已提取过的批次不会再次请求模型。
            if any(TOOLS[call["function"]["name"]].edits_memory for call in requests):
                await memory.compress_if_needed(client, retained=0)

            # 每个调用都有对应的 tool 消息，模型拿到实际结果后再确认是否成功。
            for call in requests:
                function = call["function"]
                tool_result = execute_tool(ctx, call["id"], function["name"], function["arguments"])
                tool_messages.append(
                    {
                        "role": "tool",
                        "tool_call_id": tool_result.call_id,
                        "content": json.dumps(tool_result.data, ensure_ascii=False),
                    }
                )
                yield tool_result
    except (APITimeoutError, httpx.TimeoutException) as exc:
        raise TimeoutError from exc
    except APIStatusError as exc:
        # 聊天 POST 可能已经产生费用，不自动重发。配置或参数错误靠重复提交无法解决。
        if exc.status_code == 429:
            raise ModelError("模型请求过于频繁，请稍后再试。") from exc
        if exc.status_code >= 500:
            raise ModelError("模型服务暂时不可用，请稍后再试。") from exc
        raise ModelError("模型服务拒绝了请求，请检查服务配置或请求参数。") from exc
    except (OpenAIError, httpx.RequestError, json.JSONDecodeError) as exc:
        raise ModelError("模型请求失败，请稍后重试。") from exc
