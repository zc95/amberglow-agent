"""执行一次提问的模型与工具调用循环，逐步交回正文、工具结果和最终回答。"""

import json
from collections.abc import AsyncIterator
from dataclasses import dataclass
from time import perf_counter
from uuid import uuid4

import httpx
from openai import (
    APIStatusError,
    APITimeoutError,
    AsyncOpenAI,
    LengthFinishReasonError,
    OpenAIError,
)
from openai.types.chat import (
    ChatCompletionMessageFunctionToolCallParam,
    ChatCompletionMessageParam,
    ParsedFunctionToolCall,
)

from app.agent.context import MAX_OUTPUT_TOKENS, ContextBudgetError, build_messages
from app.agent.memory import ChatMemory
from app.agent.tools import ToolContext, ToolResult, ToolStarted
from app.agent.tools.knowledge import resolve_citations
from app.agent.tools.registry import TOOL_SCHEMAS, TOOLS, execute_tool
from app.core.config import settings
from app.domain.forecast import Snapshot
from app.schemas.chat import ChatRequest

# 同一天的早晚两场、两种模式可一次查完，避免单次请求无限扩展。
MAX_TOOL_CALLS = 4
# 最多执行两轮工具，最后一次模型请求只允许根据已有结果回答。
MAX_TOOL_ROUNDS = 2
OUTPUT_LIMIT_ERROR = "回答超过长度上限，请缩小问题范围或要求简短回答。"


# 只在回答完整结束时交回记忆和用量，中断的回答不会覆盖浏览器中的记录。
@dataclass(frozen=True)
class Reply:
    text: str
    model: str
    tokens: int | None
    elapsed_ms: int
    memory: ChatMemory
    citations: list[dict]
    evidence_count: int


class ModelError(Exception):
    """模型调用失败或回答不完整。只携带可以展示给用户的提示。"""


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
) -> AsyncIterator[str | ToolStarted | ToolResult | Reply]:
    started = perf_counter()
    memory = ChatMemory(body)
    ctx = ToolContext(snap, memory)
    used_ids: set[str] = set()
    tool_messages: list[ChatCompletionMessageParam] = []
    tokens: int | None = 0
    try:
        # 首查只用用户原话。未命中时才用同场次上一个问题补查，不拼入历史回答。
        evidence = None
        queries = [body.question.strip()]
        if memory.history and memory.history[-1].question.strip() != queries[0]:
            queries.append(f"{memory.history[-1].question.strip()}\n{queries[0]}")
        for query in queries:
            retrieval = ToolStarted(uuid4().hex, "search_knowledge")
            yield retrieval
            arguments = json.dumps({"query": query}, ensure_ascii=False)
            knowledge = await execute_tool(ctx, retrieval.call_id, retrieval.name, arguments)
            yield knowledge
            if "error" in knowledge.data:
                break  # 故障时直接降级，避免叠加超时。
            if knowledge.data["passages"]:
                evidence = (knowledge, arguments)
                break

        for round_index in range(MAX_TOOL_ROUNDS + 1):
            # 先取候选再查周边。只允许首轮根据原始用户请求修改记忆，后续工具结果不能触发修改。
            allowed = {
                name
                for name, tool in TOOLS.items()
                if (not tool.needs_candidates or ctx.candidates)
                and (not tool.edits_memory or round_index == 0)
                and not tool.automatic
            }
            tools = [schema for schema in TOOL_SCHEMAS if schema["function"]["name"] in allowed]
            can_call = round_index < MAX_TOOL_ROUNDS and len(used_ids) < MAX_TOOL_CALLS
            async with client.chat.completions.stream(
                model=settings.deepseek_model,
                messages=await build_messages(client, body, ctx, tool_messages, tools, evidence),
                tools=tools,
                tool_choice="auto" if can_call else "none",
                # DeepSeek 的推理和正文共用输出预算。关闭额外推理，保留工具选择和流式回答。
                extra_body={"thinking": {"type": "disabled"}},
                # 降低同一证据下的回答波动，不能替代对证据的核对。
                temperature=0.2,
                max_tokens=MAX_OUTPUT_TOKENS,
                stream_options={"include_usage": True},
            ) as stream:
                # snapshot 是 SDK 累积的本次模型响应，包含跨分块拼好的工具参数。
                # 浏览器只接收正文增量。没有收到任何分块时，不能把空流当成成功。
                result = None
                async for event in stream:
                    if event.type == "chunk":
                        result = event.snapshot
                    elif event.type == "content.delta" and event.delta:
                        yield event.delta

            # 把本次提问涉及的每次模型请求都计入用量。
            if not result or not result.choices:
                raise ModelError("模型未返回结果，请重试。")
            tokens = (
                tokens + result.usage.total_tokens if result.usage and tokens is not None else None
            )
            answer = result.choices[0]
            if answer.finish_reason == "length":
                raise ModelError(OUTPUT_LIMIT_ERROR)
            message = answer.message
            if answer.finish_reason == "stop" and message.content and message.content.strip():
                text, citations = resolve_citations(message.content, ctx)
                if not text.strip():
                    raise ModelError("模型没有返回可用的正文，请重试。")
                yield Reply(
                    text=text,
                    citations=citations,
                    evidence_count=len(ctx.evidence),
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
                if message.content:
                    yield ToolStarted(call["id"], function["name"])
                tool_result = await execute_tool(
                    ctx, call["id"], function["name"], function["arguments"]
                )
                # 复用时原结果仍在上下文中，避免把相同证据重复发给模型。
                payload = (
                    {"reused": "已查询，请使用本轮同一调用的结果。"}
                    if tool_result.reused
                    else tool_result.data
                )
                tool_messages.append(
                    {
                        "role": "tool",
                        "tool_call_id": tool_result.call_id,
                        "content": json.dumps(payload, ensure_ascii=False),
                    }
                )
                yield tool_result
    except ContextBudgetError as exc:
        raise ModelError(str(exc)) from exc
    except (APITimeoutError, httpx.TimeoutException) as exc:
        raise TimeoutError from exc
    except LengthFinishReasonError as exc:
        # SDK 解析结构化响应时也可能在流结束前直接抛出截断异常。
        raise ModelError(OUTPUT_LIMIT_ERROR) from exc
    except APIStatusError as exc:
        # 聊天 POST 可能已经产生费用，不自动重发。配置或参数错误靠重复提交无法解决。
        if exc.status_code == 429:
            raise ModelError("模型请求过于频繁，请稍后再试。") from exc
        if exc.status_code >= 500:
            raise ModelError("模型服务暂时不可用，请稍后再试。") from exc
        raise ModelError("模型服务拒绝了请求，请检查服务配置或请求参数。") from exc
    except (OpenAIError, httpx.RequestError, json.JSONDecodeError) as exc:
        raise ModelError("模型请求失败，请稍后重试。") from exc
