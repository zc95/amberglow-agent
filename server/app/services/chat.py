"""组装多轮对话并调用模型，不依赖 HTTP 或 SSE。"""

import json
from collections.abc import AsyncIterator
from dataclasses import dataclass
from math import ceil
from time import perf_counter

import httpx
from openai import APITimeoutError, AsyncOpenAI, OpenAIError
from openai.types.chat import ChatCompletionMessageParam, ChatCompletionToolParam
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
RESERVED_TOKENS = 512

# 系统提示词由后端统一维护。把固定规则和每次变化的用户问题分开。
SYSTEM_PROMPT = """你是风光摄影助手，帮助用户判断拍摄条件、选择机位和调整拍摄参数。
用中文先说结论。简单问题用两三句话回答，用户要求展开时再详细解释。
结合历史问答理解追问。历史回答只作对话背景，不能当作已核实的天气数据。
如果用户追问的选项已不在对话中，先请用户补充选项，不猜测其内容。
摄影技巧和概念问题直接回答。查询当前城市具体场次的数据时，先调用 get_forecast。
按用户明确指定的日期、早晚和模式查询，未指定的沿用页面选择。只支持单个场次，
需要比较多个场次时请用户先选一个。其他城市请提示切换城市，不能套用当前城市的预报。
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


# 路由只需要这四个字段，不必了解 SDK 的 choices 和 usage 结构。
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
def select_history(body: ChatRequest, prompt: str) -> list[Turn]:
    remaining = TOKEN_BUDGET - MAX_OUTPUT_TOKENS - RESERVED_TOKENS
    remaining -= estimate_tokens(prompt) + estimate_tokens(body.question)
    # 工具声明也会占输入空间。原有的 512 预留给消息格式和一次精简的工具问答。
    remaining -= estimate_tokens(json.dumps(FORECAST_TOOL, ensure_ascii=False))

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
def build_messages(body: ChatRequest, snap: Snapshot) -> list[ChatCompletionMessageParam]:
    # 快照已经过当天校验。今天和页面选中日期可能不同，模型需要两者来理解“明早”。
    prompt = (
        f"{SYSTEM_PROMPT}\n北京时间今天是 {snap.events[0].day}。当前城市为{LABELS[snap.city]}，"
        f"页面选择 {body.day} {body.period}，预报模式 {body.forecast_model}。"
    )
    messages: list[ChatCompletionMessageParam] = [{"role": "system", "content": prompt}]

    for turn in select_history(body, prompt):
        messages.append({"role": "user", "content": turn.question.strip()})
        messages.append({"role": "assistant", "content": turn.answer})

    # 当前问题还没有回答，单独放在最后。
    messages.append({"role": "user", "content": body.question.strip()})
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


# 普通问题一次生成完毕。模型请求查数时，后端执行一次工具，再把结果交给模型回答。
async def stream_reply(
    client: AsyncOpenAI, body: ChatRequest, snap: Snapshot
) -> AsyncIterator[str | Reply]:
    started = perf_counter()
    messages = build_messages(body, snap)
    tokens = 0
    try:
        # auto 允许自行选择是否查数，none 让第二次请求只生成回答，避免无限调用。
        for tool_choice in ("auto", "none"):
            async with client.chat.completions.stream(
                model=settings.deepseek_model,
                messages=messages,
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

            # 仅接收一次已声明的函数调用，不执行截断的参数或模型指定的任意函数。
            calls = message.tool_calls or []
            if tool_choice != "auto" or answer.finish_reason != "tool_calls" or not calls:
                raise ModelError("模型未返回完整回答，请重试。")
            if len(calls) > 1:
                raise ModelError("请指定一个预报场次后重试。")
            call = calls[0]
            if call.type != "function" or call.function.name != "get_forecast" or not call.id:
                raise ModelError("模型请求了无效的预报工具。")

            # 先保留模型的调用请求，再用相同的 ID 关联 Python 查到的结果。
            data = run_forecast(snap, call.function.arguments)
            messages.append(
                {
                    "role": "assistant",
                    "tool_calls": [
                        {
                            "id": call.id,
                            "type": "function",
                            "function": {
                                "name": call.function.name,
                                "arguments": call.function.arguments,
                            },
                        }
                    ],
                }
            )
            messages.append(
                {
                    "role": "tool",
                    "tool_call_id": call.id,
                    "content": json.dumps(data, ensure_ascii=False),
                }
            )
    except (APITimeoutError, httpx.TimeoutException) as exc:
        raise TimeoutError from exc
    except (OpenAIError, httpx.RequestError, json.JSONDecodeError) as exc:
        raise ModelError("模型请求失败，请稍后重试。") from exc
