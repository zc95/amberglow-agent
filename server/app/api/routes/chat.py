"""拍摄助手的提问示例和多轮问答。"""

import asyncio
import json
import logging
from collections.abc import AsyncIterator
from contextlib import aclosing
from dataclasses import replace
from datetime import date

from fastapi import APIRouter, HTTPException, Request, Response
from langchain.chat_models import BaseChatModel

from app.agent.plans import PlanRun, PlanUnavailable, describe
from app.agent.runner import ModelError, Reply, stream_reply
from app.agent.tools import ToolResult, ToolStarted
from app.agent.tools.forecast import SceneUnavailable, SnapshotExpired, select_event
from app.agent.tools.registry import TOOLS
from app.api.identity import session
from app.api.streaming import event_stream, sse
from app.core.config import ROOT, settings
from app.db import chat_memory, plans, snapshots
from app.domain.astronomy import Period
from app.domain.forecast import Snapshot
from app.schemas.chat import ChatInput, ChatRequest
from app.schemas.forecast import City
from app.schemas.plan import NewPlan

router = APIRouter()

# 从开始生成到最终回答共用一份时间预算，模型多轮调用不会重新计时。
REPLY_TIMEOUT_SECONDS = 45

# 启动时按文件顺序加载，前两批优先展示新功能。所有城市和场次共用通用问法。
_examples = json.loads((ROOT / "data/assistant/examples.json").read_text(encoding="utf-8"))


# 一次返回全部示例，前端在本地换一批，无需再次请求。
@router.get("/chat/examples")
async def chat_examples() -> list[dict[str, str]]:
    return _examples


# 工具和聊天使用同一套校验规则。HTTP 状态码只由路由决定。
async def validate_scene(body: ChatRequest) -> Snapshot:
    snap = await snapshots.by_id(str(body.snapshot_id))
    try:
        select_event(snap, body.day, body.period)
    except SnapshotExpired as exc:
        raise HTTPException(404, str(exc)) from exc
    except SceneUnavailable as exc:
        raise HTTPException(422, str(exc)) from exc
    # 校验通过的快照直接给工具使用，避免再次查库或误用更新后的快照。
    return snap


# 路由只负责把查询记录编码为前端已有的步骤格式。每种工具的展示方式由注册表提供。
def step_title(name: str, trace: list[dict]) -> str:
    if TOOLS[name].automatic and any(row.get("method") == name for row in trace):
        return "结合上轮问题补查资料"
    return TOOLS[name].title


def tool_step(result: ToolResult, trace: list[dict]) -> dict:
    tool = TOOLS[result.name]
    title = step_title(result.name, trace)
    failed = "error" in result.data
    detail = result.data["error"] if failed else tool.detail(result.data)
    return {
        "step": f"{title}失败" if failed else title,
        "detail": f"复用本次结果 · {detail}" if result.reused else detail,
        "method": result.name,
        "tool_call_id": result.call_id,
        "ms": result.elapsed_ms,
        **({"retrieval": result.retrieval} if result.retrieval else {}),
        # 部分地点缺测也要保留其余查询明细。
        "warning": failed or result.data.get("partial", False),
    }


# 完成时一并返回查数步骤，刷新页面后展开历史回答仍能看到同样的记录。
def answer_payload(reply: Reply, trace: list[dict]) -> dict:
    memory = reply.memory
    # 后续工具结果可能挤掉候选资料。最终记录同时展示筛选量和实际交给模型的段数。
    for row in trace:
        if (retrieval := row.get("retrieval")) and retrieval["selected"]:
            row["retrieval"] = {**retrieval, "provided": reply.evidence_count}
    model_ms = max(0, reply.elapsed_ms - memory.elapsed_ms - sum(row["ms"] for row in trace))
    if memory.calls:
        # 复用已有的步骤面板，展示额外的成本，不在步骤里重复展示用户隐私。
        usage = f"{memory.tokens} tokens" if memory.tokens is not None else "用量未知"
        summary = {
            "step": "整理拍摄条件",
            "detail": usage if memory.updated else f"未更新，沿用已有条件 · {usage}",
            "ms": memory.elapsed_ms,
            "warning": not memory.updated,
        }
        # 记忆压缩发生在固定检索后，主动修改之前。
        index = next(
            (i for i, row in enumerate(trace) if row.get("method") == "edit_memory"), len(trace)
        )
        trace = [*trace[:index], summary, *trace[index:]]
    steps = [*trace, {"step": "生成回答", "detail": "", "ms": model_ms, "warning": False}]
    return {
        "answer": reply.text.splitlines(),
        "citations": reply.citations,
        **({"components": reply.components} if reply.components else {}),
        "mode": reply.model,
        "elapsed_ms": reply.elapsed_ms,
        "tokens": reply.tokens,
        **({"action": reply.action} if reply.action else {}),
        **({"plan": reply.plan} if reply.plan else {}),
        "memory_usage": {
            "calls": memory.calls,
            "tokens": memory.tokens,
            "updated": memory.updated,
        },
        "trace": steps,
        "steps": [row["step"] for row in steps],
        "card": None,
    }


async def commit_reply(
    pool, owner, body, snap, revision, item: Reply, operation_id, weather, client
) -> Reply:
    """草稿与本轮对话一起提交，遗忘或并发冲突时一并回滚。"""
    async with pool.connection() as conn, conn.transaction():
        if item.proposal:
            run = PlanRun(weather, client, evidence=item.plan_evidence)
            new = NewPlan(
                operation_id=operation_id,
                snapshot_id=body.snapshot_id,
                **item.proposal.model_dump(),
            )
            view = await plans.apply_in_transaction(conn, owner, new, run)
            tokens = (
                item.tokens + run.tokens
                if item.tokens is not None and run.tokens is not None
                else None
            )
            item = replace(item, text=describe(view), plan=view, tokens=tokens)
        await chat_memory.persist(conn, owner, body, snap.city, revision, item)
        return item


# 每次查询完成先发 step，生成正文时发 delta，最终只发一次 answer。
async def answer_events(
    client: BaseChatModel,
    body: ChatRequest,
    snap: Snapshot,
    *,
    owner=None,
    services=None,
    operation_id=None,
) -> AsyncIterator[str]:
    trace = []
    loop = asyncio.get_running_loop()
    started = loop.time()
    deadline = started + REPLY_TIMEOUT_SECONDS
    pool = services.agent_pool if services else None
    weather = services.client if services else None
    try:
        if pool:
            async with asyncio.timeout_at(deadline):
                body, revision = await chat_memory.restore(pool, owner, body)
        # 浏览器停止接收时，及时关闭内层生成器，让它退出模型流的 async with。
        async with aclosing(
            stream_reply(
                client,
                body,
                snap,
                weather=weather,
                plans_enabled=bool(pool) and settings.plans_enabled,
                memory_enabled=bool(pool),
            )
        ) as replies:
            while loop.time() < deadline:
                # anext 取下一条进度或正文。只在等待生成时挂超时，避免取消框架发送 SSE 的操作。
                async with asyncio.timeout_at(deadline):
                    item = await anext(replies, None)
                if item is None:
                    return
                if isinstance(item, str):
                    yield sse({"delta": item})
                elif isinstance(item, ToolStarted):
                    # 临时进度会被同一调用的实际结果替换，不进入最终轨迹或重复计时。
                    yield sse(
                        {
                            "step": step_title(item.name, trace),
                            "tool_call_id": item.call_id,
                            "pending": True,
                            "detail": "",
                            "ms": 0,
                            "warning": False,
                        }
                    )
                elif isinstance(item, ToolResult):
                    step = tool_step(item, trace)
                    trace.append(step)
                    yield sse(step)
                else:
                    if pool:
                        async with asyncio.timeout_at(deadline):
                            item = await commit_reply(
                                pool,
                                owner,
                                body,
                                snap,
                                revision,
                                item,
                                operation_id,
                                weather,
                                client,
                            )
                        item = replace(
                            item,
                            elapsed_ms=round((loop.time() - started) * 1000),
                        )
                    yield sse(answer_payload(item, trace))
                    return
            # 如果上一次发送耗时过长，直接结束，不再发起下一轮模型请求。
            raise TimeoutError
    # 此时已发出 SSE 响应头，不能再改 HTTP 状态码。只通知失败，不发送最终回答。
    except TimeoutError:
        yield sse({"error": "回答超时，请稍后重试。"})
    except chat_memory.MemoryConflict:
        yield sse({"error": "对话已在其他页面更新或清空，请重试。"})
    except (
        ModelError,
        plans.PlanConflict,
        PlanUnavailable,
        SnapshotExpired,
        SceneUnavailable,
    ) as exc:
        yield sse({"error": str(exc)})
    except Exception as exc:
        logging.getLogger(__name__).warning("chat_failed type=%s", type(exc).__name__)
        yield sse({"error": "助手服务暂不可用，请稍后重试。"})


# 路由负责接收提问，把模型调用结果转换成 HTTP 响应。
@router.post("/chat")
async def chat(data: ChatInput, request: Request):
    body = ChatRequest(**data.model_dump(exclude={"operation_id"}))
    client = request.app.state.chat_model
    if client is None:
        raise HTTPException(503, "拍摄助手尚未配置模型密钥。")

    # 开始推流前完成校验，无效场次不请求模型。
    snap = await validate_scene(body)
    headers = Response()
    owner = session(request, headers, create=True) if request.app.state.agent_pool else None
    result = event_stream(
        answer_events(
            client,
            body,
            snap,
            owner=owner,
            services=request.app.state,
            operation_id=data.operation_id,
        )
    )
    if owner:
        result.headers["set-cookie"] = headers.headers["set-cookie"]
    return result


@router.delete("/chat/memory", status_code=204)
async def clear_memory(
    request: Request,
    response: Response,
    city: City | None = None,
    day: date | None = None,
    period: Period | None = None,
):
    scene = None
    if any(v is not None for v in (city, day, period)):
        if not (city and day and period):
            raise HTTPException(422, "请提供完整的场次。")
        scene = chat_memory.scene_key(city, day, period)
    if pool := request.app.state.agent_pool:
        owner = session(request, response, create=True)
        await chat_memory.clear(pool, owner, scene)
