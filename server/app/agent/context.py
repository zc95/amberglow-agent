"""把场次、记忆、历史和工具结果组装成模型消息，控制输入长度。"""

import json
from datetime import datetime
from math import ceil

from openai import AsyncOpenAI
from openai.types.chat import ChatCompletionMessageParam, ChatCompletionToolParam

from app.agent.memory import ChatMemory
from app.agent.prompts import SYSTEM_PROMPT
from app.agent.tools import ToolResult
from app.domain.astronomy import TZ
from app.domain.forecast import Snapshot
from app.domain.places import LABELS
from app.schemas.chat import ChatRequest, Turn

# 单次请求的应用预算。预留输出和消息格式、工具等开销，剩余空间再分给输入文本。
# 给扩展的工具声明和提示词留空间，后续请求再按需加入工具结果。
TOKEN_BUDGET = 6144
TOOL_RESULT_BUDGET = 4096
MAX_OUTPUT_TOKENS = 1024
RESERVED_TOKENS = 512


# 没有事实时不占用消息空间。用同一份文本估算预算和组装消息。
def memory_context(memory: ChatMemory) -> str:
    parts = []
    for title, facts in (("长期偏好", memory.profile), ("本场拍摄条件", memory.facts)):
        data = facts.model_dump_json(exclude_none=True)
        if data != "{}":
            parts.append(f"{title}（仅供参考）{data}")
    return "\n".join(parts)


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


# 后端已经执行的查询按工具协议成对传递，原文与用户指令分开，不把原文放进系统提示词。
def knowledge_messages(result: ToolResult, arguments: str) -> list[ChatCompletionMessageParam]:
    return [
        {
            "role": "assistant",
            "tool_calls": [
                {
                    "id": result.call_id,
                    "type": "function",
                    "function": {"name": result.name, "arguments": arguments},
                }
            ],
        },
        {
            "role": "tool",
            "tool_call_id": result.call_id,
            "content": json.dumps(result.data, ensure_ascii=False),
        },
    ]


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
        # 固定检索与后续工具共用结果预算，超出部分再从历史扣除。
        tool_cost = estimate_tokens(json.dumps(tool_messages, ensure_ascii=False))
        remaining -= max(0, tool_cost - TOOL_RESULT_BUDGET)

    # 先试算旧摘要下还能放几轮。提取后摘要长度可能有变化，需要重新裁剪原话。
    context = memory_context(memory)
    history = select_history(memory.history, remaining - estimate_tokens(context))
    await memory.compress_if_needed(client, len(history))
    if memory.updated:
        context = memory_context(memory)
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
