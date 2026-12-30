"""把场次、记忆、历史和工具结果组装成模型消息，控制输入长度。"""

import json
from datetime import datetime
from math import ceil

from langchain.chat_models import BaseChatModel
from openai.types.chat import ChatCompletionMessageParam, ChatCompletionToolParam

from app.agent.memory import ChatMemory
from app.agent.prompts import FINAL_PROMPT, SYSTEM_PROMPT
from app.agent.tools import ToolContext, ToolResult
from app.domain.astronomy import TZ
from app.domain.places import LABELS
from app.schemas.chat import ChatRequest, Turn

# 单次请求的应用预算。预留输出和消息格式、工具等开销，剩余空间再分给输入文本。
TOKEN_BUDGET = 6656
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


class ContextBudgetError(Exception):
    """必要消息已超过预算，不能只发送半条工具结果。"""


def json_cost(value: object) -> int:
    return estimate_tokens(json.dumps(value, ensure_ascii=False))


# 知识库只提供辅助材料。优先保留实时工具的完整调用和结果，再按排名放入整段资料。
# 预算不足时同时撤下对应引用，不能让模型引用本次回答没有读到的原文。
def fit_evidence(
    ctx: ToolContext,
    knowledge: tuple[ToolResult, str] | None,
    tool_messages: list[ChatCompletionMessageParam],
    remaining: int,
) -> list[ChatCompletionMessageParam]:
    if knowledge is None:
        return tool_messages
    result, arguments = knowledge
    passages = result.data["passages"]
    call = {
        "id": result.call_id,
        "type": "function",
        "function": {"name": result.name, "arguments": arguments},
    }
    while ctx.evidence:
        data = {"passages": passages[: len(ctx.evidence)]}
        combined = [
            {"role": "assistant", "content": "", "tool_calls": [call]},
            {
                "role": "tool",
                "tool_call_id": result.call_id,
                "content": json.dumps(data, ensure_ascii=False),
            },
            *tool_messages,
        ]
        if json_cost(combined) <= remaining:
            return combined
        ctx.evidence.popitem()  # collect 按排名依次插入，末尾的相关性最低。
    return tool_messages


# 每个请求单独构建消息列表。角色由后端指定，不接受浏览器自定义的系统消息。
async def build_messages(
    client: BaseChatModel,
    body: ChatRequest,
    ctx: ToolContext,
    tool_messages: list[ChatCompletionMessageParam],
    tools: list[ChatCompletionToolParam],
    knowledge: tuple[ToolResult, str] | None = None,
) -> list[ChatCompletionMessageParam]:
    # 今天和页面选择可能不同。排除已结束的场次，避免用户问“今天”时又查已经过去的日出。
    snap, memory = ctx.snap, ctx.memory
    now = datetime.now(TZ)
    today = "、".join(e.period for e in snap.events if e.day == now.date() and e.end > now)
    prompt = (
        f"{SYSTEM_PROMPT}\n北京时间今天是 {now.date()}，今日剩余场次为{today or '无'}。"
        f"当前城市为{LABELS[snap.city]}，"
        f"页面选择 {body.day} {body.period}，预报模式 {body.forecast_model}。"
    )
    if not ctx.memory_enabled:
        prompt += "\n本次没有启用会话记忆，不能承诺记住或修改信息。"
    final_only = bool(tool_messages) and not tools
    messages: list[ChatCompletionMessageParam] = [{"role": "system", "content": prompt}]

    # 每次决策都扣除工具声明、调用参数和返回结果，剩余空间分给摘要和历史。
    remaining = TOKEN_BUDGET - MAX_OUTPUT_TOKENS - RESERVED_TOKENS
    remaining -= estimate_tokens(prompt) + estimate_tokens(body.question)
    # 只估算本轮实际开放的工具，避免尚未开放的声明过早挤掉历史。
    remaining -= json_cost(tools)
    if final_only:
        remaining -= estimate_tokens(FINAL_PROMPT)

    # 压缩可能改变记忆长度，每次都按实际要发给模型的内容重新核算。
    def allocate():
        context = memory_context(memory)
        available = remaining - estimate_tokens(context)
        if json_cost(tool_messages) > available:
            raise ContextBudgetError("本次查询内容过多，请减少比较的场次或地点。")
        calls = fit_evidence(ctx, knowledge, tool_messages, available)
        history = select_history(memory.history, available - json_cost(calls))
        return context, history, calls

    context, history, calls = allocate()
    await memory.compress_if_needed(client, len(history))
    if memory.updated:
        context, history, calls = allocate()
    if context:
        # 服务端恢复的拍摄条件和偏好来自用户，按 user 角色提供，不能拼进 system。
        messages.append({"role": "user", "content": context})
    for turn in history:
        messages.append({"role": "user", "content": turn.question.strip()})
        messages.append({"role": "assistant", "content": turn.answer})

    # 当前问题放在历史之后，本轮的工具调用之前。
    messages.append({"role": "user", "content": body.question.strip()})
    # 工具请求和所有对应的结果必须整体保留，不能混进历史滑动窗口。
    messages.extend(calls)
    if final_only:
        # 在所有工具响应之后明确结束查询，避免模型在正文中模拟下一轮调用。
        messages.append({"role": "system", "content": FINAL_PROMPT})
    return messages
