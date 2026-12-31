"""LangGraph 编排固定检索和受限工具调用，LangChain 处理模型消息和流式响应。"""

import json
from collections.abc import AsyncGenerator, AsyncIterator, Callable
from contextlib import aclosing
from dataclasses import dataclass, field
from operator import add
from time import perf_counter
from typing import Annotated, TypedDict
from uuid import uuid4

import httpx
from langchain.chat_models import BaseChatModel
from langchain.messages import AIMessage, AIMessageChunk, ToolCall, ToolMessage
from langchain_core.messages import convert_to_openai_messages
from langgraph.graph import START, StateGraph
from langgraph.prebuilt import ToolNode, tools_condition
from langgraph.runtime import Runtime
from openai import (
    APIStatusError,
    APITimeoutError,
    LengthFinishReasonError,
    OpenAIError,
)

from app.agent.context import MAX_OUTPUT_TOKENS, ContextBudgetError, build_messages
from app.agent.harness import measure_model, record_usage
from app.agent.memory import ChatMemory
from app.agent.readings import ReadingStream
from app.agent.tools import ToolContext, ToolResult, ToolStarted
from app.agent.tools.knowledge import resolve_citations
from app.agent.tools.nearby import comparison_cards
from app.agent.tools.page import page_action
from app.agent.tools.registry import BOUND_TOOLS, TOOL_SCHEMAS, TOOLS, execute_tool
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
    action: dict | None = None
    components: list[dict] = field(default_factory=list)


class ModelError(Exception):
    """模型调用失败或回答不完整。只携带可以展示给用户的提示。"""


@dataclass(frozen=True)
class ChatRun:
    model: BaseChatModel
    body: ChatRequest
    tools: ToolContext


class ChatState(TypedDict):
    knowledge: tuple[ToolResult, str] | None
    # 只追加本次问答的工具请求和执行结果。旧对话每轮按剩余预算重新选取。
    messages: Annotated[list[AIMessage | ToolMessage], add]
    tokens: int | None


async def retrieve(state: ChatState, runtime: Runtime[ChatRun]) -> dict:
    ctx = runtime.context.tools
    question = runtime.context.body.question.strip()
    queries = [question]
    history = ctx.memory.history
    if history and history[-1].question.strip() != question:
        queries.append(f"{history[-1].question.strip()}\n{question}")
    for query in queries:
        started = ToolStarted(uuid4().hex, "search_knowledge")
        runtime.stream_writer(started)
        arguments = json.dumps({"query": query}, ensure_ascii=False)
        result = await execute_tool(ctx, started.call_id, started.name, arguments)
        runtime.stream_writer(result)
        if "error" in result.data:
            break  # 只有未命中才补查，故障时直接降级。
        if result.data["passages"]:
            return {"knowledge": (result, arguments)}
    return {"knowledge": None}


def validate_tool_calls(calls: list[ToolCall], allowed: set[str], used_ids: set[str]) -> None:
    if len(used_ids) + len(calls) > MAX_TOOL_CALLS:
        raise ModelError("一次最多调用四次工具，请缩小查询范围。")
    seen = used_ids.copy()
    for call in calls:
        if call["name"] not in allowed:
            raise ModelError("模型请求了本轮不可用的工具。")
        call_id = call.get("id")
        if not call_id or not call_id.strip() or call_id in seen:
            raise ModelError("工具调用标识缺失或重复，请重试。")
        seen.add(call_id)


async def read_answer(
    stream: AsyncGenerator[AIMessageChunk], emit: Callable[[str], None]
) -> AIMessageChunk:
    # 只把正文逐段推给页面。LangChain 按索引合并跨分块的工具参数和用量。
    answer: AIMessageChunk | None = None
    pending = ""
    try:
        async with aclosing(stream) as chunks:
            async for chunk in chunks:
                answer = chunk if answer is None else answer + chunk
                if not chunk.text:
                    continue
                # 上游偶尔把工具控制标记当正文返回。保留可能跨分块的开头，禁止展示或执行。
                pending += chunk.text
                if "<｜" in pending or "<|" in pending:
                    raise ModelError("模型未返回完整回答，请重试。")
                if pending.endswith("<"):
                    continue
                emit(pending)
                pending = ""
            if pending:
                emit(pending)
    except ValueError as exc:
        # 空流也可能由适配器主动报错，不把上游响应细节透传到浏览器。
        raise ModelError("模型未返回结果，请重试。") from exc
    if answer is None:
        raise ModelError("模型未返回结果，请重试。")
    return answer


async def ask_model(state: ChatState, runtime: Runtime[ChatRun]) -> dict:
    run = runtime.context
    ctx = run.tools
    if ctx.memory.pending_forget:
        # 删除请求以服务端提示结束，避免模型提前宣称已经删除。
        return {
            "messages": [AIMessage(content="已提出遗忘请求，确认后才会删除。")],
            "tokens": state["tokens"],
        }
    used_ids = {m.tool_call_id for m in state["messages"] if isinstance(m, ToolMessage)}
    rounds = sum(isinstance(m, AIMessage) for m in state["messages"])
    # 先取候选再查周边。只有首轮能改记忆，工具返回的内容不能触发后续修改。
    allowed = {
        name
        for name, tool in TOOLS.items()
        if not tool.automatic
        and (name != "propose_forecast_switch" or rounds == 0)
        and (not tool.needs_candidates or ctx.candidates)
        and (not tool.edits_memory or (ctx.memory_enabled and rounds == 0))
    }
    can_call = rounds < MAX_TOOL_ROUNDS and len(used_ids) < MAX_TOOL_CALLS
    schemas = [s for s in TOOL_SCHEMAS if can_call and s["function"]["name"] in allowed]
    model = run.model.bind_tools(schemas, tool_choice="auto" if can_call else "none")
    messages = await build_messages(
        run.model,
        run.body,
        ctx,
        convert_to_openai_messages(state["messages"]),
        schemas,
        state["knowledge"],
    )

    checked = ReadingStream(runtime.stream_writer, ctx.results)
    async with measure_model("answer", [messages, schemas], MAX_OUTPUT_TOKENS) as row:
        answer = await read_answer(model.astream(messages), checked.push)
        record_usage(row, answer.usage_metadata)
    reason = answer.response_metadata.get("finish_reason")
    if reason == "length":
        raise ModelError(OUTPUT_LIMIT_ERROR)
    tokens = state["tokens"]
    usage = answer.usage_metadata
    tokens = tokens + usage["total_tokens"] if usage and tokens is not None else None

    if reason == "stop" and not (answer.tool_calls or answer.invalid_tool_calls):
        checked.finish()
        if checked.invalid:
            raise ModelError("回答中的天气读数与本轮预报不符或缺少依据，请重试。")
        final = AIMessage(content=str(answer.text), response_metadata=answer.response_metadata)
        return {"messages": [final], "tokens": tokens}

    calls = answer.tool_calls
    if not can_call or reason != "tool_calls" or not calls or answer.invalid_tool_calls:
        raise ModelError("模型未返回完整回答，请重试。")
    # 流式解析允许临时补齐半截 JSON。执行前按完整 JSON 再核实整批，防止误改记忆。
    for part in answer.tool_call_chunks:
        try:
            json.loads(part["args"] or "")
        except json.JSONDecodeError as exc:
            raise ModelError("模型返回的工具参数不完整，请重试。") from exc
    validate_tool_calls(calls, allowed, used_ids)
    if answer.text:
        for call in calls:
            runtime.stream_writer(ToolStarted(call["id"], call["name"]))
    for call in calls:
        if TOOLS[call["name"]].edits_memory:
            # 遗忘提议保留原始上下文，无需为即将丢弃的摘要再请求模型。
            args = call["args"]
            profile = args.get("profile", {})
            if (
                isinstance(profile, dict)
                and None not in args.values()
                and None not in profile.values()
            ):
                await ctx.memory.compress_if_needed(run.model, retained=0)
            break
    return {"messages": [AIMessage(content="", tool_calls=calls)], "tokens": tokens}


def build_graph():
    graph = StateGraph(ChatState, context_schema=ChatRun)
    graph.add_node("retrieve", retrieve)
    graph.add_node("model", ask_model)
    graph.add_node("tools", ToolNode(BOUND_TOOLS, handle_tool_errors=False))
    graph.add_edge(START, "retrieve")
    graph.add_edge("retrieve", "model")
    # 由最后一条 AIMessage 决定执行工具还是结束。
    graph.add_conditional_edges("model", tools_condition)
    graph.add_edge("tools", "model")
    return graph.compile()


# 进程共享编译后的图。每次提问创建独立状态和工具上下文，不跨请求保存消息。
chat_graph = build_graph()


async def stream_reply(
    client: BaseChatModel,
    body: ChatRequest,
    snap: Snapshot,
    *,
    weather: httpx.AsyncClient | None = None,
    memory_enabled: bool = True,
) -> AsyncIterator[str | ToolStarted | ToolResult | Reply]:
    started = perf_counter()
    memory = ChatMemory(body)
    ctx = ToolContext(
        snap,
        memory,
        scene=body,
        weather=weather,
        memory_enabled=memory_enabled,
    )
    run = ChatRun(client, body, ctx)
    state = ChatState(messages=[], tokens=0, knowledge=None)
    try:
        stream = chat_graph.astream(
            state, context=run, stream_mode=["custom", "values"], version="v2"
        )
        async with aclosing(stream) as events:
            async for event in events:
                if event["type"] == "custom":
                    yield event["data"]
                elif event["type"] == "values":
                    state = event["data"]

        # 只有图正常结束才提交最终回答，取消时不交付记忆变更。
        answer = state["messages"][-1]
        text, citations = resolve_citations(str(answer.text), ctx)
        if not text.strip():
            raise ModelError("模型没有返回可用的正文，请重试。")
        tokens = state["tokens"]
        yield Reply(
            text=text,
            citations=citations,
            components=comparison_cards(ctx),
            action=None if memory.pending_forget else page_action(ctx),
            evidence_count=len(ctx.evidence),
            model=answer.response_metadata.get("model_name") or settings.deepseek_model,
            tokens=tokens + memory.tokens
            if tokens is not None and memory.tokens is not None
            else None,
            elapsed_ms=round((perf_counter() - started) * 1000),
            memory=memory,
        )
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
