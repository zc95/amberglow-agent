"""组装多轮对话并调用模型，不依赖 HTTP 或 SSE。"""

import json
from collections.abc import AsyncIterator
from dataclasses import dataclass
from math import ceil
from time import perf_counter

import httpx
from openai import APITimeoutError, AsyncOpenAI, OpenAIError
from openai.types.chat import (
    ChatCompletionMessageFunctionToolCallParam,
    ChatCompletionMessageParam,
    ChatCompletionToolParam,
    ParsedFunctionToolCall,
)
from pydantic import ValidationError

from app.core.config import settings
from app.domain.forecast import Snapshot
from app.domain.places import LABELS
from app.schemas.chat import ChatRequest, Turn
from app.services.forecast_tool import (
    ForecastArgs,
    SceneUnavailable,
    SnapshotExpired,
    get_forecast,
)

# 单次请求的应用预算。预留输出和消息格式、工具等开销，剩余空间再分给输入文本。
TOKEN_BUDGET = 4096
MAX_OUTPUT_TOKENS = 1024
# 同一天的早晚两场、两种模式可一次查完，避免单次请求无限扩展。
MAX_TOOL_CALLS = 4
RESERVED_TOKENS = 512

# 系统提示词由后端统一维护。把固定规则和每次变化的用户问题分开。
SYSTEM_PROMPT = """你是风光摄影助手，帮助用户判断拍摄条件、选择机位和调整拍摄参数。
用中文先说结论。简单问题用两三句话回答，用户要求展开时再详细解释。
结合历史问答理解追问。历史回答只作对话背景，不能当作已核实的天气数据。
如果用户追问的选项已不在对话中，先请用户补充选项，不猜测其内容。
摄影技巧和概念问题直接回答。查询当前城市具体场次的数据时，先调用 get_forecast。
每次 get_forecast 只查一个日期、场次和模式。一轮需要多份预报时，在同一条回复中
一次提出所有调用，最多四次。每份都要重新查，不能沿用历史读数或假设两场相同。
用户明确问某一天但没指定早晚时，分别查当天朝霞和晚霞，即使上轮只问了早晨。
明确指定场次就只查所问场次，未指定日期和模式时沿用页面选择。比较模式时分别查
GFS 和 ECMWF，云量相减用“个百分点”。其他城市请提示切换城市。
逐项说明查到的结果。查不到的场次说明原因，不用其他场次代替。
每份预报只代表 valid_at 对应的时刻。即使早晚读数相同，也不能据此推断全天。
只问某一项读数时，简短回答该项和对应时刻，无需列出其他指标或拍摄建议。
查数时直接发起工具调用，不先输出说明。回答注明地点、场次和模式，保留预报的不确定性。
只引用本次工具返回的数据，0 是有效值，null 表示缺测。火烧云指数不代表发生概率。
缺少当地预报时，简短说明暂时无法判断，再给一条现场观察建议。"""


# tools 只描述函数的用途和参数。模型看不到 Python 函数体，也不能指定快照 ID。
FORECAST_TOOL: ChatCompletionToolParam = {
    "type": "function",
    "function": {
        "name": "get_forecast",
        "description": "查询当前城市今天或明天某一场朝霞或晚霞的云量、时间和拍摄条件。",
        "parameters": ForecastArgs.model_json_schema(),
    },
}


# 每次工具执行完就交给路由一条真实记录。ID 与发给模型的工具结果一一对应。
@dataclass(frozen=True)
class ToolResult:
    call_id: str
    data: dict
    elapsed_ms: int


# 最终回答只包含正文和统计，工具过程由路由单独转成 SSE 步骤。
@dataclass(frozen=True)
class Reply:
    text: str
    model: str
    tokens: int | None
    elapsed_ms: int


class ModelError(Exception):
    """模型调用失败或回答不完整。只携带可以展示给用户的提示。"""


# 请求前粗估中英文文本长度。按 3 个 ASCII 字符或 1 个其他字符计 1 Token。
# 这只是裁剪历史的参考，实际用量以模型返回的 usage 为准。
def estimate_tokens(text: str) -> int:
    ascii_count = sum(char.isascii() for char in text)
    return ceil(ascii_count / 3) + (len(text) - ascii_count)


# 系统规则和本轮问题始终保留。历史从新到旧选，放不下时停止，避免跨过一轮接错话。
def select_history(body: ChatRequest, prompt: str, tool_tokens: int) -> list[Turn]:
    remaining = TOKEN_BUDGET - MAX_OUTPUT_TOKENS - RESERVED_TOKENS
    remaining -= estimate_tokens(prompt) + estimate_tokens(body.question)
    # 两次请求都带工具声明。第二次还要给实际的调用参数和查询结果留出空间。
    remaining -= estimate_tokens(json.dumps(FORECAST_TOOL, ensure_ascii=False)) + tool_tokens

    selected = []
    for turn in reversed(body.history):
        if turn.scene_key != body.scene_key:
            continue
        cost = estimate_tokens(turn.question) + estimate_tokens(turn.answer)
        if cost > remaining:
            break
        selected.append(turn)
        remaining -= cost

    # 模型仍按原来的先后顺序阅读问答。
    return selected[::-1]


# 每个请求单独构建消息列表。角色由后端指定，不接受浏览器自定义的系统消息。
def build_messages(
    body: ChatRequest, snap: Snapshot, tool_messages: list[ChatCompletionMessageParam]
) -> list[ChatCompletionMessageParam]:
    # 快照已经过当天校验。今天和页面选中日期可能不同，模型需要两者来理解“明早”。
    prompt = (
        f"{SYSTEM_PROMPT}\n北京时间今天是 {snap.events[0].day}。当前城市为{LABELS[snap.city]}，"
        f"页面选择 {body.day} {body.period}，预报模式 {body.forecast_model}。"
    )
    messages: list[ChatCompletionMessageParam] = [{"role": "system", "content": prompt}]

    tool_tokens = (
        estimate_tokens(json.dumps(tool_messages, ensure_ascii=False)) if tool_messages else 0
    )
    for turn in select_history(body, prompt, tool_tokens):
        messages.append({"role": "user", "content": turn.question.strip()})
        messages.append({"role": "assistant", "content": turn.answer})

    # 当前问题放在历史之后，本轮的工具调用之前。
    messages.append({"role": "user", "content": body.question.strip()})
    # 工具请求和所有对应的结果必须整体保留，不能混进历史滑动窗口。
    messages.extend(tool_messages)
    return messages


# arguments 是模型生成的 JSON 字符串，只有通过 Pydantic 校验才能传给预报函数。
def run_forecast(snap: Snapshot, arguments: str) -> dict:
    try:
        args = ForecastArgs.model_validate_json(arguments)
        return get_forecast(snap, args)
    except ValidationError:
        return {"error": "预报参数不正确，请确认日期、早晚和模式。"}
    except (SceneUnavailable, SnapshotExpired) as exc:
        return {"error": str(exc)}


# 同一条 assistant 消息里可以提出多个调用。先核对整批，再执行，避免 ID 重复串错结果。
def forecast_calls(
    calls: list[ParsedFunctionToolCall],
) -> list[ChatCompletionMessageFunctionToolCallParam]:
    if len(calls) > MAX_TOOL_CALLS:
        raise ModelError("一次最多查询四份预报，请缩小查询范围。")
    seen = set()
    requests: list[ChatCompletionMessageFunctionToolCallParam] = []
    for call in calls:
        if call.type != "function" or call.function.name != "get_forecast":
            raise ModelError("模型请求了无效的预报工具。")
        if not call.id or call.id in seen:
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


# 普通问题请求一次模型。需要查数时，收集这一批工具结果后再统一请求一次模型。
async def stream_reply(
    client: AsyncOpenAI, body: ChatRequest, snap: Snapshot
) -> AsyncIterator[str | ToolResult | Reply]:
    started = perf_counter()
    tool_messages: list[ChatCompletionMessageParam] = []
    tokens = 0
    try:
        # auto 允许自行选择是否查数，none 让第二次请求只生成回答，避免无限调用。
        for tool_choice in ("auto", "none"):
            async with client.chat.completions.stream(
                model=settings.deepseek_model,
                messages=build_messages(body, snap, tool_messages),
                tools=[FORECAST_TOOL],
                tool_choice=tool_choice,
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

            # 查数和生成回答是两次模型请求，一起计入本轮用量。
            if not result or not result.choices:
                raise ModelError("模型未返回结果，请重试。")
            if result.usage:
                tokens += result.usage.total_tokens
            answer = result.choices[0]
            message = answer.message
            if answer.finish_reason == "stop" and message.content and message.content.strip():
                yield Reply(
                    text=message.content,
                    model=result.model or settings.deepseek_model,
                    tokens=tokens or None,
                    elapsed_ms=round((perf_counter() - started) * 1000),
                )
                return

            # 只有第一轮可以提出工具调用，参数必须已经接收完整。
            calls = message.tool_calls or []
            if tool_choice != "auto" or answer.finish_reason != "tool_calls" or not calls:
                raise ModelError("模型未返回完整回答，请重试。")
            # 只追加一条 assistant 消息，其中保留这次提出的全部调用。
            requests = forecast_calls(calls)
            tool_messages.append({"role": "assistant", "tool_calls": requests})

            # 后端逐个读取同一份内存快照，不额外请求天气服务。每次执行对应一条 tool 消息。
            for call in requests:
                before = perf_counter()
                data = run_forecast(snap, call["function"]["arguments"])
                elapsed = round((perf_counter() - before) * 1000)
                tool_messages.append(
                    {
                        "role": "tool",
                        "tool_call_id": call["id"],
                        "content": json.dumps(data, ensure_ascii=False),
                    }
                )
                yield ToolResult(call["id"], data, elapsed)
    except (APITimeoutError, httpx.TimeoutException) as exc:
        raise TimeoutError from exc
    except (OpenAIError, httpx.RequestError, json.JSONDecodeError) as exc:
        raise ModelError("模型请求失败，请稍后重试。") from exc
