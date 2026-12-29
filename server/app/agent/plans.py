"""一次操作跑到下一次人工确认或结束。检查点仅含可序列化的计划数据。"""

import asyncio
import json
from dataclasses import dataclass
from datetime import datetime
from typing import TypedDict

import httpx
from langchain.chat_models import BaseChatModel
from langgraph.checkpoint.postgres.aio import AsyncPostgresSaver
from langgraph.graph import END, START, StateGraph
from langgraph.runtime import Runtime
from langgraph.types import interrupt

from app.agent.prompts import PLAN_PROMPT
from app.agent.rag.release import read_release
from app.agent.tools.forecast import ForecastArgs, get_forecast, select_event
from app.agent.tools.knowledge import SEARCH_TIMEOUT, PhotoRetriever
from app.core.config import settings
from app.db import snapshots
from app.domain.astronomy import TZ
from app.schemas.plan import Advice, Conditions
from app.services.forecast import evaluate


class PlanUnavailable(Exception):
    """无法安全生成或确认计划，事务回滚后可继续原草稿。"""


@dataclass
class PlanRun:
    weather: httpx.AsyncClient
    model: BaseChatModel | None
    tokens: int | None = 0
    evidence: tuple[int | None, dict[int, str]] | None = None


class PlanState(TypedDict, total=False):
    schema_version: int
    city: str
    conditions: dict
    snapshot_id: str
    forecast: dict
    advice: dict
    release: int | None
    sources: list[int]
    status: str
    question: str | None
    confirming: bool


def clarify(state: PlanState) -> dict:
    if not state["conditions"].get("subject"):
        return {"status": "clarifying", "question": "这次想拍什么主题？"}
    return {"status": "preparing", "question": None}


async def observe(state: PlanState, runtime: Runtime[PlanRun]) -> dict:
    """过期时复用预报服务的批次检查、并发锁和额度限制。"""
    args = Conditions.model_validate(state["conditions"])
    snap = await snapshots.latest(state["city"])
    now = datetime.now(TZ)
    if (
        not snap
        or not snap.events
        or snap.events[0].day != now.date()
        or (now - snap.fetched_at).total_seconds() >= settings.forecast_ttl
    ):
        snap = None
        async for result in evaluate(state["city"], runtime.context.weather):
            if result.get("status") in ("cache", "live"):
                snap = result["snapshot"]
        if not snap:
            raise PlanUnavailable("预报暂时无法更新，不能确认过期数据。")
    select_event(snap, args.day, args.period)
    facts = get_forecast(
        snap, ForecastArgs(day=args.day, period=args.period, forecast_model=args.forecast_model)
    )
    # 新快照需要展示给用户再次核对，不能替用户确认变动后的草稿。
    same = state.get("snapshot_id") == snap.id and facts == state.get("forecast")
    status = "confirmed" if state.get("confirming") and same else "preparing"
    return {"forecast": facts, "snapshot_id": snap.id, "status": status, "confirming": False}


async def compose(state: PlanState, runtime: Runtime[PlanRun]) -> dict:
    run = runtime.context
    if run.model is None:
        raise PlanUnavailable("尚未配置拍摄助手。")
    conditions = state["conditions"]
    # 聊天发起时复用当轮已经筛选的证据，避免查两遍或混入不同版本。
    # 通过计划接口单独创建、修改或重新生成时，按当前主题和器材重新查询。
    if run.evidence is not None:
        release_id, passages = run.evidence
    else:
        async with asyncio.timeout(SEARCH_TIMEOUT):
            release = await read_release()
            release_id = release.id if release else None
            passages = {}
            if release:
                query = " ".join(
                    str(conditions[key]) for key in ("subject", "equipment") if conditions.get(key)
                )
                docs = await PhotoRetriever(document_ids=release.document_ids).ainvoke(query)
                passages = {doc.metadata["chunk_id"]: doc.page_content for doc in docs}
    payload = {
        "conditions": conditions,
        "forecast": state["forecast"],
        "passages": list(passages.values()),
    }
    answer = await run.model.ainvoke(
        [("system", PLAN_PROMPT), ("human", json.dumps(payload, ensure_ascii=False))],
        response_format={"type": "json_object"},
        max_tokens=512,
    )
    if answer.response_metadata.get("finish_reason") != "stop":
        raise PlanUnavailable("计划生成不完整，请重试。")
    advice = Advice.model_validate_json(answer.text)
    run.tokens = answer.usage_metadata["total_tokens"] if answer.usage_metadata else None
    return {
        "advice": advice.model_dump(),
        "status": "draft",
        "release": release_id,
        "sources": list(passages),
    }


def review(state: PlanState) -> dict:
    # 恢复会重跑该节点。interrupt 前不查数、不调用模型、不写入业务表。
    decision = interrupt({"status": state["status"], "question": state["question"]})
    if decision["action"] == "cancel":
        return {"status": "cancelled"}
    if decision["action"] == "confirm":
        return {"confirming": True}
    merged = Conditions.model_validate(state["conditions"] | decision["changes"])
    return {"conditions": merged.model_dump(mode="json"), "confirming": False}


def workflow(saver: AsyncPostgresSaver):
    graph = StateGraph(PlanState, context_schema=PlanRun)
    graph.add_node("clarify", clarify)
    graph.add_node("observe", observe)
    graph.add_node("compose", compose)
    graph.add_node("review", review)
    graph.add_edge(START, "clarify")
    graph.add_conditional_edges("clarify", lambda s: "review" if s["question"] else "observe")
    graph.add_conditional_edges(
        "observe", lambda s: END if s["status"] == "confirmed" else "compose"
    )
    graph.add_edge("compose", "review")
    graph.add_conditional_edges(
        "review", lambda s: END if s["status"] == "cancelled" else "clarify"
    )
    return graph.compile(checkpointer=saver)


def describe(view: dict) -> str:
    if view["question"]:
        return view["question"]
    facts, advice = view["forecast"], view["advice"]
    start, end = (t[11:16] for t in facts["shooting_window"])
    morning = facts["period"] == "morning"
    label = "日出" if morning else "日落"
    solar = facts["sunrise" if morning else "sunset"][11:16]
    return (
        f"{facts['city']} {facts['day']} · {view['conditions']['subject']}（待确认）\n"
        f"拍摄时段 {start}–{end}，{label} {solar}，太阳方位 {facts['solar_azimuth_deg']}°（正北顺时针）。\n"
        f"{advice['technique']}\n备选方案　{advice['alternative']}"
    )
