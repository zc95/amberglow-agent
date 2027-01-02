"""只在回答完成后保存可恢复的上下文，不存模型中间消息和工具结果。"""

import hashlib
from datetime import date
from time import time
from uuid import UUID, uuid4

from langgraph.checkpoint.base import empty_checkpoint
from langgraph.store.base import GetOp, PutOp
from langgraph.store.postgres.aio import AsyncPostgresStore

from app.agent.tools.knowledge import CITATION
from app.db.checkpoints import lock_owner, saver
from app.db.operations import archive, request_info
from app.schemas.chat import (
    HISTORY_ROUNDS,
    ChatRequest,
    ForgetDecision,
    Profile,
    SceneMemory,
    SceneRef,
    ShootingFacts,
    Turn,
)


class MemoryConflict(Exception):
    """生成过程中，其他请求已更新或清空记忆。"""


def scene_key(city: str, day: date, period: str) -> str:
    return f"{city}/{day}/{period}"


def thread_key(owner: str, body: SceneRef) -> str:
    key = f"{owner}/{body.snapshot_id}/{body.day}/{body.period}/{body.forecast_model}"
    return "chat-" + hashlib.sha256(key.encode()).hexdigest()


def config(thread: str):
    return {"configurable": {"thread_id": thread, "checkpoint_ns": ""}}


async def load_thread(conn, thread):
    checkpoint = await saver(conn).aget(config(thread))
    return checkpoint["channel_values"]["conversation"] if checkpoint else {}


async def write_thread(conn, thread, value):
    # 每场仅保留最新一份。删除旧检查点、写新检查点在同一事务内完成。
    storage = saver(conn)
    await storage.adelete_thread(thread)
    checkpoint = empty_checkpoint()
    checkpoint["channel_values"] = {"conversation": value}
    checkpoint["channel_versions"] = {"conversation": 1}
    await storage.aput(
        config(thread), checkpoint, {"source": "update", "step": 1}, checkpoint["channel_versions"]
    )


async def version(conn, owner):
    row = await (
        await conn.execute(
            "SELECT revision FROM chat_owners WHERE owner=%s AND expires_at>now()",
            (owner,),
        )
    ).fetchone()
    return row["revision"] if row else None


async def restore(pool, owner, body: ChatRequest):
    async with pool.connection() as conn, conn.transaction():
        await lock_owner(conn, owner)
        if ctx := request_info.get():
            await archive(
                conn, owner, scene_key(ctx.city, body.day, body.period), body.question, None
            )
        revision = await version(conn, owner)
        if revision is None:
            await erase_owner(conn, owner)
            revision = uuid4()
            await conn.execute(
                "INSERT INTO chat_owners VALUES(%s,%s,now()+interval '30 days')", (owner, revision)
            )
            return body, revision
        (item,) = await AsyncPostgresStore(conn).abatch([GetOp(("profiles", owner), "preferences")])
        thread = thread_key(owner, body)
        valid = await (
            await conn.execute(
                "SELECT thread_id FROM chat_threads WHERE owner=%s AND thread_id=%s AND expires_at>now()",
                (owner, thread),
            )
        ).fetchone()
        state = await load_thread(conn, thread) if valid else {}
        return body.model_copy(
            update={
                "profile": Profile.model_validate(item.value if item else {}),
                "history": [Turn.model_validate(turn) for turn in state.get("history", [])],
                "memory": SceneMemory(
                    **body.model_dump(include={"snapshot_id", "day", "period", "forecast_model"}),
                    facts=ShootingFacts.model_validate(state.get("facts", {})),
                ),
            }
        ), revision


async def remove_threads(conn, owner, scene=None):
    removed = await (
        await conn.execute(
            """DELETE FROM chat_threads WHERE owner=%s AND (%s::text IS NULL OR scene=%s)
           RETURNING thread_id""",
            (owner, scene, scene),
        )
    ).fetchall()
    for row in removed:
        await saver(conn).adelete_thread(row["thread_id"])


async def erase_owner(conn, owner):
    await remove_threads(conn, owner)
    await AsyncPostgresStore(conn).abatch([PutOp(("profiles", owner), "preferences", None)])
    await conn.execute("DELETE FROM chat_owners WHERE owner=%s", (owner,))


async def clear(pool, owner, scene=None):
    async with pool.connection() as conn, conn.transaction():
        await lock_owner(conn, owner)
        await conn.execute(
            "DELETE FROM ops.dialogues WHERE owner=%s AND (%s::text IS NULL OR scene=%s)",
            (owner, scene, scene),
        )
        if scene is None:
            await erase_owner(conn, owner)
        else:
            await remove_threads(conn, owner, scene)
            await conn.execute(
                "UPDATE chat_owners SET revision=%s WHERE owner=%s", (uuid4(), owner)
            )


async def invalidate_old_values(conn, owner, thread, previous: Profile, patch):
    # 设备改口或遗忘时，其他场次的旧原话、摘要也不能再次唤回旧值。
    changed = {k: v for k, v in patch.items() if v is None or getattr(previous, k) not in (None, v)}
    if not changed:
        return
    rows = await (
        await conn.execute(
            "SELECT thread_id FROM chat_threads WHERE owner=%s AND thread_id<>%s FOR UPDATE",
            (owner, thread),
        )
    ).fetchall()
    for row in rows:
        key = row["thread_id"]
        facts = (await load_thread(conn, key)).get("facts", {})
        facts.pop("summary", None)
        for k, v in changed.items():
            if v is None or facts.get(k) == getattr(previous, k):
                facts.pop(k, None)
        await write_thread(conn, key, {"history": [], "facts": facts})


async def persist(conn, owner, body: ChatRequest, city: str, revision: UUID, reply):
    memory = reply.memory
    thread = thread_key(owner, body)
    history = list(memory.history)
    if not memory.skip_turn and not memory.pending_forget:
        text = CITATION.sub("", reply.text).strip()
        if len(text) > 2048:
            text = text[:1010] + "…[中间省略]…" + text[-1010:]
        history.append(
            Turn(
                **body.model_dump(
                    include={"snapshot_id", "day", "period", "forecast_model", "question"}
                ),
                answer=text,
                summarized_before=memory.updated,
            )
        )
    value = {
        "facts": memory.facts.model_dump(exclude_none=True),
        "history": [turn.model_dump(mode="json") for turn in history[-HISTORY_ROUNDS:]],
    }
    await lock_owner(conn, owner)
    if await version(conn, owner) != revision:
        raise MemoryConflict
    next_revision = uuid4()
    await conn.execute(
        """INSERT INTO chat_owners VALUES(%s,%s,now()+interval '30 days')
        ON CONFLICT(owner) DO UPDATE SET revision=excluded.revision,expires_at=excluded.expires_at""",
        (owner, next_revision),
    )
    if memory.pending_forget:
        # 原样保留本轮开始前的状态。取消时也不应用模型可能生成的摘要。
        value = {
            "facts": body.memory.facts.model_dump(exclude_none=True) if body.memory else {},
            "history": [t.model_dump(mode="json") for t in body.history],
            "forget": {
                "fields": memory.pending_forget,
                "expires": time() + 300,
                "revision": str(next_revision),
            },
        }
    elif memory.profile_patch:
        profile = memory.profile.model_dump(exclude_none=True)
        await AsyncPostgresStore(conn).abatch(
            [PutOp(("profiles", owner), "preferences", profile or None)]
        )
        await invalidate_old_values(conn, owner, thread, body.profile, memory.profile_patch)
    await conn.execute(
        """INSERT INTO chat_threads VALUES(%s,%s,%s,now()+interval '48 hours')
        ON CONFLICT(thread_id) DO UPDATE SET expires_at=excluded.expires_at""",
        (thread, owner, scene_key(city, body.day, body.period)),
    )
    await write_thread(conn, thread, value)
    await archive(conn, owner, scene_key(city, body.day, body.period), body.question, reply.text)
    return next_revision


async def decide_forget(pool, owner: str, decision: ForgetDecision):
    """只有当前浏览器刚收到的一次提议可用，客户端不能指定待删字段。"""
    thread = thread_key(owner, decision)
    async with pool.connection() as conn, conn.transaction():
        await lock_owner(conn, owner)
        if await version(conn, owner) != decision.revision:
            raise MemoryConflict
        value = await load_thread(conn, thread)
        proposal = value.pop("forget", None)
        if (
            not proposal
            or proposal.get("revision") != str(decision.revision)
            or proposal["expires"] <= time()
        ):
            raise MemoryConflict
        if decision.confirm:
            await conn.execute("DELETE FROM ops.dialogues WHERE owner=%s", (owner,))
            fields = proposal["fields"]
            profile_keys = {
                k.removeprefix("profile."): None for k in fields if k.startswith("profile.")
            }
            if profile_keys:
                (item,) = await AsyncPostgresStore(conn).abatch(
                    [GetOp(("profiles", owner), "preferences")]
                )
                previous = Profile.model_validate(item.value if item else {})
                kept = previous.model_dump(exclude=set(profile_keys), exclude_none=True)
                await AsyncPostgresStore(conn).abatch(
                    [PutOp(("profiles", owner), "preferences", kept or None)]
                )
                await invalidate_old_values(conn, owner, thread, previous, profile_keys)
            # 原话和摘要也可能包含旧值。删掉跨场偏好时同步失效其他线程的旧上下文。
            for field in {*fields, *profile_keys, "summary"}:
                value["facts"].pop(field, None)
            value["history"] = []
        await conn.execute("UPDATE chat_owners SET revision=%s WHERE owner=%s", (uuid4(), owner))
        await write_thread(conn, thread, value)


async def purge_memory(pool):
    async with pool.connection() as conn, conn.transaction():
        owners = await (
            await conn.execute(
                """SELECT owner FROM chat_owners WHERE expires_at<=now()
               UNION SELECT owner FROM chat_threads WHERE expires_at<=now() LIMIT 100"""
            )
        ).fetchall()
    for row in owners:
        owner = row["owner"]
        async with pool.connection() as conn, conn.transaction():
            await lock_owner(conn, owner)
            if not await version(conn, owner):
                await erase_owner(conn, owner)
            else:
                removed = await (
                    await conn.execute(
                        "DELETE FROM chat_threads WHERE owner=%s AND expires_at<=now() RETURNING thread_id",
                        (owner,),
                    )
                ).fetchall()
                for record in removed:
                    await saver(conn).adelete_thread(record["thread_id"])
