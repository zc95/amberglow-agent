"""在已迁移的 PostgreSQL 测试库内使用随机 schema，绝不扫描真实用户。"""

import asyncio
import hashlib
import json
import os
import secrets
from contextlib import asynccontextmanager
from datetime import date
from types import SimpleNamespace
from unittest.mock import AsyncMock
from uuid import uuid4

import httpx
import psycopg
import pytest
from langchain.messages import AIMessageChunk
from langgraph.store.postgres.aio import AsyncPostgresStore
from psycopg import sql
from psycopg.rows import dict_row
from psycopg_pool import AsyncConnectionPool
from sqlalchemy.engine import make_url

from app.agent.memory import ChatMemory
from app.agent.runner import Reply
from app.agent.tools import knowledge
from app.api.identity import COOKIE
from app.api.routes.chat import answer_events
from app.db import chat_memory as mem
from app.main import app
from app.schemas.chat import ChatRequest, MemoryChange, Profile


@asynccontextmanager
async def isolated_pool():
    url = os.getenv("RAG_TEST_DATABASE_URL")
    if not url:
        pytest.skip("设置 RAG_TEST_DATABASE_URL 后运行 PostgreSQL 记忆回归")
    dsn = make_url(url).set(drivername="postgresql").render_as_string(hide_password=False)
    schema = "memory_test_" + uuid4().hex
    ident = sql.Identifier(schema)
    async with await psycopg.AsyncConnection.connect(dsn, autocommit=True) as admin:
        await admin.execute(sql.SQL("CREATE SCHEMA {}").format(ident))
        try:
            async with AsyncConnectionPool(
                dsn,
                open=False,
                min_size=1,
                max_size=4,
                kwargs={
                    "autocommit": True,
                    "row_factory": dict_row,
                    "options": f"-c search_path={schema}",
                },
            ) as pool:
                async with pool.connection() as conn:
                    for name in ("chat_owners", "chat_threads"):
                        await conn.execute(
                            sql.SQL("CREATE TABLE {0} (LIKE shooting.{0} INCLUDING ALL)").format(
                                sql.Identifier(name)
                            )
                        )
                    await mem.saver(conn).setup()
                    await AsyncPostgresStore(conn).setup()
                yield pool
        finally:
            await admin.execute(sql.SQL("DROP SCHEMA {} CASCADE").format(ident))


def test_postgres_confirmation_and_conflicts(monkeypatch):
    async def run():
        async with isolated_pool() as pool:
            monkeypatch.setattr(app.state, "agent_pool", pool, raising=False)
            token = secrets.token_urlsafe(32)
            owner = hashlib.sha256(token.encode()).hexdigest()
            body = ChatRequest(
                snapshot_id=uuid4(),
                day=date.today(),
                period="morning",
                forecast_model="GFS",
                question="我用理光",
            )
            other = body.model_copy(update={"period": "evening"})

            async def save(request, revision, change=None):
                memory = ChatMemory(request)
                if change:
                    assert "error" not in memory.edit_from_user(change)
                async with pool.connection() as conn, conn.transaction():
                    return await mem.persist(
                        conn,
                        owner,
                        request,
                        "320500",
                        revision,
                        Reply("已收到", "mock", 1, 1, memory, [], 0),
                    )

            initial, rev = await mem.restore(pool, owner, body)
            await save(initial, rev, MemoryChange(profile=Profile(equipment="理光")))
            evening, rev = await mem.restore(pool, owner, other)
            assert evening.profile.equipment == "理光" and not evening.history
            results = await asyncio.gather(
                save(evening, rev), save(evening, rev), return_exceptions=True
            )
            assert sum(isinstance(x, mem.MemoryConflict) for x in results) == 1

            monkeypatch.setattr(knowledge, "read_release", AsyncMock(return_value=None))

            async def stream(messages):
                yield AIMessageChunk(
                    content="",
                    tool_calls=[
                        dict(name="edit_memory", args={"profile": {"equipment": None}}, id="clear")
                    ],
                    response_metadata={"finish_reason": "tool_calls"},
                )

            async def propose():
                current, _ = await mem.restore(pool, owner, body)
                assert current.profile.equipment == "理光" and current.history
                model = SimpleNamespace(bind_tools=lambda *a, **kw: SimpleNamespace(astream=stream))
                events = [
                    json.loads(line.removeprefix("data: "))
                    async for line in answer_events(
                        model,
                        body.model_copy(update={"question": "忘记我的设备"}),
                        SimpleNamespace(city="320500", events=[]),
                        owner=owner,
                        services=SimpleNamespace(agent_pool=pool, client=None),
                    )
                ]
                proposal = events[-1]["forget"]
                assert proposal["fields"] == ["profile.equipment"]
                assert "理光" not in str(events)
                restored, rev = await mem.restore(pool, owner, body)
                assert proposal["revision"] == str(rev)
                assert restored.profile.equipment == "理光" and restored.history == current.history
                return dict(
                    **body.model_dump(
                        mode="json", exclude={"profile", "history", "question", "memory"}
                    ),
                    revision=str(rev),
                    confirm=True,
                )

            async with httpx.AsyncClient(
                transport=httpx.ASGITransport(app=app), base_url="http://testserver"
            ) as client:

                async def decide(data):
                    return (await client.post("/api/chat/memory/forget", json=data)).status_code

                data = await propose()
                assert await decide(data) == 409
                client.cookies.clear()
                client.cookies.set(COOKIE, token, domain="testserver.local")
                assert await decide(data | {"fields": ["profile.habit"]}) == 422
                assert await decide(data | {"confirm": "false"}) == 422
                assert await decide(data | {"period": "evening"}) == 409
                assert await decide(data | {"confirm": False}) == 204
                assert await decide(data) == 409
                data = await propose()
                with monkeypatch.context() as clock:
                    clock.setattr(mem, "time", lambda: float("inf"))
                    assert await decide(data) == 409
                later = await save(
                    *await mem.restore(pool, owner, other),
                    MemoryChange(profile=Profile(equipment=None)),
                )
                assert await decide(data) == 409
                # 两个场次都有提议，不能拿晚场新版本处理早场旧卡片。
                mixed = data | {"revision": str(later)}
                assert await decide(mixed | {"confirm": False}) == 409
                assert await decide(mixed) == 409
                assert await decide(mixed | {"period": "evening", "confirm": False}) == 204
                data = await propose()
                assert await decide(data) == 204
                assert await decide(data) == 409
            for request in (body, other):
                current, rev = await mem.restore(pool, owner, request)
                assert current.profile.equipment is None and not current.history
            await mem.clear(pool, owner)
            with pytest.raises(mem.MemoryConflict):
                await save(current, rev)

    asyncio.run(run())


def test_postgres_thread_and_profile_expire_independently():
    async def run():
        async with isolated_pool() as pool:
            owner = uuid4().hex
            body = ChatRequest(
                snapshot_id=uuid4(),
                day=date.today(),
                period="morning",
                forecast_model="GFS",
                question="我用理光",
            )
            current, rev = await mem.restore(pool, owner, body)
            memory = ChatMemory(current)
            memory.edit_from_user(MemoryChange(profile=Profile(equipment="理光")))
            async with pool.connection() as conn, conn.transaction():
                await mem.persist(
                    conn, owner, current, "320500", rev, Reply("ok", "mock", 1, 1, memory, [], 0)
                )
                await conn.execute("UPDATE chat_threads SET expires_at=now()")
            await mem.purge_memory(pool)
            current, rev = await mem.restore(pool, owner, body)
            assert not current.history and current.profile.equipment == "理光"
            async with pool.connection() as conn:
                assert not await mem.load_thread(conn, mem.thread_key(owner, body))
                await conn.execute("UPDATE chat_owners SET expires_at=now()")
            await mem.purge_memory(pool)
            current, new_rev = await mem.restore(pool, owner, body)
            assert not current.profile.equipment and new_rev != rev

    asyncio.run(run())


@pytest.mark.parametrize("with_summary", [False, True])
def test_scene_equipment_follow_up(with_summary):
    async def run():
        async with isolated_pool() as pool:
            owner = uuid4().hex
            body = ChatRequest(
                snapshot_id=uuid4(),
                day=date.today(),
                period="morning",
                forecast_model="GFS",
                question="这次带手机，给两个方案",
            )

            async def turn(question, equipment):
                current, rev = await mem.restore(
                    pool, owner, body.model_copy(update={"question": question})
                )
                memory = ChatMemory(current)
                assert "error" not in memory.edit_from_user(MemoryChange(equipment=equipment))
                async with pool.connection() as conn, conn.transaction():
                    await mem.persist(
                        conn,
                        owner,
                        current,
                        "320500",
                        rev,
                        Reply("一、手持。二、上三脚架。", "mock", 1, 1, memory, [], 0),
                    )
                follow, _ = await mem.restore(
                    pool, owner, body.model_copy(update={"question": "第二个方案怎么拍？"})
                )
                assert follow.memory.facts.equipment == equipment
                return follow.history

            if with_summary:
                current, rev = await mem.restore(pool, owner, body)
                memory = ChatMemory(current)
                memory.edit(MemoryChange(summary="之前在湖边拍过"))
                async with pool.connection() as conn, conn.transaction():
                    await mem.persist(
                        conn,
                        owner,
                        current,
                        "320500",
                        rev,
                        Reply("好", "mock", 1, 1, memory, [], 0),
                    )
            first = await turn(body.question, "手机")
            assert len(first) == 1 and "三脚架" in first[0].answer
            assert len(await turn("还是手机", "手机")) == 2
            assert not await turn("改用相机", "相机")

    asyncio.run(run())
