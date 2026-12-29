"""在同一个 PostgreSQL 事务中提交 LangGraph 检查点、计划版本和幂等结果。"""

import asyncio
import hashlib
import json
from uuid import UUID, uuid4

from langgraph.types import Command
from psycopg.types.json import Jsonb
from psycopg_pool import AsyncConnectionPool

from app.agent.plans import PlanRun, workflow
from app.agent.tools.forecast import select_event
from app.db import snapshots
from app.db.checkpoints import lock_owner, saver
from app.schemas.plan import Decision, NewPlan

PLAN_TTL = 48 * 3600
ACTIONS = {
    "clarifying": ["modify", "cancel"],
    "draft": ["modify", "confirm", "cancel"],
    "confirmed": [],
    "cancelled": [],
}


class PlanConflict(Exception):
    pass


class PlanMissing(Exception):
    pass


async def purge_expired(pool: AsyncConnectionPool) -> int:
    async with pool.connection() as conn, conn.transaction():
        rows = await (
            await conn.execute(
                "SELECT id FROM plans WHERE expires_at <= now() LIMIT 100 FOR UPDATE SKIP LOCKED"
            )
        ).fetchall()
        for row in rows:
            await saver(conn).adelete_thread(str(row["id"]))
            await conn.execute("DELETE FROM plans WHERE id=%s", (row["id"],))
        return len(rows)


async def read_plans(pool, owner: str, plan_id: UUID | None = None):
    async with pool.connection() as conn:
        sql = "SELECT view FROM plans WHERE owner=%s AND expires_at>now()"
        if plan_id:
            row = await (await conn.execute(sql + " AND id=%s", (owner, plan_id))).fetchone()
            if not row:
                raise PlanMissing
            return row["view"]
        rows = await (
            await conn.execute(sql + " ORDER BY expires_at DESC LIMIT 50", (owner,))
        ).fetchall()
        return [row["view"] for row in rows]


async def clear_plans(pool, owner: str, plan_id: UUID | None = None):
    async with pool.connection() as conn, conn.transaction():
        await lock_owner(conn, owner)
        sql = "SELECT id FROM plans WHERE owner=%s"
        params = (owner,)
        if plan_id:
            sql += " AND id=%s"
            params = (owner, plan_id)
        rows = await (await conn.execute(sql + " FOR UPDATE", params)).fetchall()
        for row in rows:
            await saver(conn).adelete_thread(str(row["id"]))
            await conn.execute("DELETE FROM plans WHERE id=%s", (row["id"],))


async def apply_plan(
    pool, owner: str, request: NewPlan | Decision, run: PlanRun, plan_id: UUID | None = None
):
    async with asyncio.timeout(40), pool.connection() as conn, conn.transaction():
        return await apply_in_transaction(conn, owner, request, run, plan_id)


async def apply_in_transaction(conn, owner, request, run, plan_id=None):
    data = request.model_dump(mode="json", exclude_unset=True)
    fingerprint = hashlib.sha256(
        json.dumps([str(plan_id), data], sort_keys=True).encode()
    ).hexdigest()
    await lock_owner(conn, owner)
    prior = await (
        await conn.execute(
            """SELECT fingerprint,result FROM operations o JOIN plans p ON p.id=o.plan_id
            WHERE o.owner=%s AND operation_id=%s AND p.expires_at>now()""",
            (owner, request.operation_id),
        )
    ).fetchone()
    if prior:
        if prior["fingerprint"] != fingerprint:
            raise PlanConflict("操作编号已用于不同请求。")
        return prior["result"]

    if isinstance(request, NewPlan):
        snap = await snapshots.by_id(str(request.snapshot_id))
        select_event(snap, request.day, request.period)
        plan_id = uuid4()
        version = 1
        initial = {
            "schema_version": 1,
            "city": snap.city,
            "conditions": request.model_dump(mode="json", exclude={"operation_id", "snapshot_id"}),
        }
    else:
        row = await (
            await conn.execute(
                """SELECT version,view FROM plans WHERE id=%s AND owner=%s
                AND expires_at>now() FOR UPDATE""",
                (plan_id, owner),
            )
        ).fetchone()
        if not row:
            raise PlanMissing
        if row["version"] != request.version or row["view"]["schema_version"] != 1:
            raise PlanConflict("计划版本已更新，请重新加载。")
        if request.action not in ACTIONS[row["view"]["status"]]:
            raise PlanConflict("当前计划状态不允许此操作。")
        version = request.version + 1
        initial = Command(resume=data)

    graph = workflow(saver(conn))
    config = {"configurable": {"thread_id": str(plan_id)}}
    state = await graph.ainvoke(initial, config, context=run, durability="sync")
    status = state["status"]
    if bool(state.get("__interrupt__")) != bool(ACTIONS[status]):
        raise PlanConflict("计划暂停状态异常，请重新加载。")
    view = {
        key: state.get(key)
        for key in (
            "schema_version",
            "city",
            "conditions",
            "snapshot_id",
            "forecast",
            "advice",
            "release",
            "sources",
            "status",
            "question",
        )
    }
    view.update(id=str(plan_id), version=version, actions=ACTIONS[status])
    row = await (
        await conn.execute(
            """INSERT INTO plans(id,owner,version,view,expires_at)
           VALUES(%s,%s,%s,%s,clock_timestamp()+%s * interval '1 second')
           ON CONFLICT(id) DO UPDATE SET version=excluded.version,view=excluded.view
           WHERE plans.owner=excluded.owner AND plans.version=excluded.version-1
                AND plans.expires_at>clock_timestamp()
           RETURNING expires_at""",
            (plan_id, owner, version, Jsonb(view), PLAN_TTL),
        )
    ).fetchone()
    if not row:
        raise PlanConflict("计划已过期或发生变更。")
    view["expires_at"] = row["expires_at"].isoformat()
    await conn.execute("UPDATE plans SET view=%s WHERE id=%s", (Jsonb(view), plan_id))
    await conn.execute(
        "INSERT INTO operations(owner,operation_id,plan_id,fingerprint,result) VALUES (%s,%s,%s,%s,%s)",
        (owner, request.operation_id, plan_id, fingerprint, Jsonb(view)),
    )
    return view
