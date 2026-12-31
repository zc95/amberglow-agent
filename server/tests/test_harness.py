import asyncio
import json
from datetime import date, datetime, timedelta
from types import SimpleNamespace
from unittest.mock import AsyncMock

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import select
from sqlalchemy.ext.asyncio import async_sessionmaker, create_async_engine

from app.agent import harness
from app.api.chat_guard import MAX_BODY, ChatGuard
from app.api.identity import COOKIE
from app.api.routes import chat
from app.core.config import Settings, settings
from app.db import chat_quota
from app.db.models import Base, ChatSpend, ChatVisitorUsage
from app.domain.astronomy import TZ
from app.main import app


def test_chat_body_and_quota(monkeypatch):
    client = TestClient(app)
    response = client.post(
        "/api/chat", content=b" " * (MAX_BODY + 1), headers={"content-type": "application/json"}
    )
    assert response.status_code == 413
    assert len(response.headers["x-request-id"]) == 32
    assert (
        client.post(
            "/api/chat", content=b" " * MAX_BODY, headers={"content-type": "application/json"}
        ).status_code
        == 422
    )


def test_concurrent_questions_from_same_browser_share_global_slots(monkeypatch):
    limit = 20

    async def run():
        entered = asyncio.Event()
        release = asyncio.Event()

        async def blocked(scope, receive, send):
            if scope["path"] == "/api/health":
                return "ok"
            if guard.active == limit:
                entered.set()
            await release.wait()

        guard = ChatGuard(blocked)
        scope = {
            "type": "http",
            "method": "POST",
            "path": "/api/chat",
            "headers": [(b"cookie", f"{COOKIE}={'x' * 43}".encode())],
        }
        send = AsyncMock()
        tasks = [asyncio.create_task(guard(scope.copy(), None, send)) for _ in range(limit)]
        await asyncio.wait_for(entered.wait(), 2)
        assert send.await_count == 0
        await guard(scope.copy(), None, send)
        start, body = [call.args[0] for call in send.await_args_list]
        assert start["status"] == 429 and dict(start["headers"])[b"retry-after"] == b"1"
        assert "人数较多" in json.loads(body["body"])["detail"]
        assert await guard({**scope, "path": "/api/health", "method": "GET"}, None, send) == "ok"
        tasks[0].cancel()
        with pytest.raises(asyncio.CancelledError):
            await tasks[0]
        assert guard.active == limit - 1
        release.set()
        await asyncio.gather(*tasks[1:])
        await guard(scope.copy(), None, send)
        assert guard.active == 0 and send.await_count == 2
        assert harness.current.get() is None

    monkeypatch.setattr(settings, "chat_concurrent", limit)
    asyncio.run(run())


def test_atomic_budget_and_unknown_usage(monkeypatch, tmp_path):
    async def run():
        engine = create_async_engine(f"sqlite+aiosqlite:///{tmp_path}/budget.db")
        async with engine.begin() as conn:
            await conn.run_sync(Base.metadata.create_all)
        sessions = async_sessionmaker(engine)
        monkeypatch.setattr(harness, "sessions", sessions)
        monkeypatch.setattr(settings, "environment", "production")
        day = date(2020, 1, 1)
        result = await asyncio.gather(
            *(harness.reserve(day, 6, 10) for _ in range(2)), return_exceptions=True
        )
        assert sum(isinstance(e, harness.BudgetExceeded) for e in result) == 1
        trace = harness.Trace()
        harness.current.set(trace)
        async with harness.measure_model("answer", "abc", 100) as row:
            harness.record_usage(
                row,
                {
                    "input_tokens": 100,
                    "output_tokens": 5,
                    "input_token_details": {"cache_read": 20},
                },
            )
        assert trace.report()["cost_nano"] == 200800
        with pytest.raises(TimeoutError):
            async with harness.measure_model("memory", "abc", 100):
                raise TimeoutError
        assert trace.report()["cost_nano"] is None and trace.report()["tokens"] is None
        async with sessions() as db:
            assert await db.scalar(
                select(ChatSpend.nano).where(ChatSpend.day != day)
            ) == 200800 + harness.cost(4101, 100)
        await engine.dispose()

    asyncio.run(run())


def test_release_probe_is_independent(monkeypatch):
    from app.agent.rag.release import Release
    from app.api.routes import system

    client = TestClient(app)
    probe = "/api/health/knowledge"
    assert client.get(probe).status_code == 503
    monkeypatch.setattr(system, "read_release", AsyncMock(return_value=Release(7, (2, 9))))
    search = AsyncMock(side_effect=[RuntimeError("private path"), [], [object()]])
    monkeypatch.setattr(system, "search", search)
    clock = [0]
    monkeypatch.setattr(system, "monotonic", lambda: clock[0])
    monkeypatch.setattr(system, "_probe_cache", None)
    missing = client.get(probe)
    assert missing.status_code == 503 and "private" not in missing.text
    assert client.get(probe).status_code == 503
    assert search.await_count == 1
    clock[0] += 3
    assert client.get(probe).status_code == 503
    clock[0] += 3
    assert client.get(probe).json() == dict(
        ok=True, release=7, documents=2, rerank=settings.rag_rerank
    )
    assert search.await_args.kwargs["document_ids"] == (2, 9)
    assert client.get(probe).status_code == 200
    assert search.await_count == 3
    system.read_release.return_value = Release(8, (1,))
    assert client.get(probe).status_code == 503
    assert search.await_count == 4


def test_rejected_reservation_never_starts_model(monkeypatch):
    async def run():
        monkeypatch.setattr(settings, "environment", "production")
        monkeypatch.setattr(settings, "chat_daily_cny", 0)
        trace = harness.Trace()
        harness.current.set(trace)
        with pytest.raises(harness.BudgetExceeded):
            async with harness.measure_model("answer", "private", 1024):
                pytest.fail("额度不足时仍发起了模型请求")
        assert trace.report()["calls"] == 0 and trace.report()["cost_nano"] == 0

    asyncio.run(run())


def test_quota_defaults():
    cfg = Settings(_env_file=None)
    assert (cfg.chat_concurrent, cfg.chat_daily_cny, cfg.chat_visitor_daily) == (20, 5, 50)


def test_daily_claim_atomic_and_expires(monkeypatch, tmp_path):
    async def run():
        engine = create_async_engine(f"sqlite+aiosqlite:///{tmp_path}/daily.db")
        async with engine.begin() as conn:
            await conn.run_sync(Base.metadata.create_all)
        sessions = async_sessionmaker(engine)
        monkeypatch.setattr(chat_quota, "sessions", sessions)
        day = date(2026, 12, 31)
        claim = chat_quota.claim_question
        results = await asyncio.gather(*(claim("same", day, 1) for _ in range(4)))
        assert sum(results) == 1
        assert await claim("other", day, 1)
        assert await claim("same", day + timedelta(days=1), 1)
        async with sessions() as db:
            assert len((await db.scalars(select(ChatVisitorUsage))).all()) == 3
        await chat_quota.purge_questions(day + timedelta(days=1))
        async with sessions() as db:
            only = (await db.scalars(select(ChatVisitorUsage))).one()
            assert only.questions == 1 and only.day > day and only.visitor != "same"
        await engine.dispose()

    asyncio.run(run())


def test_daily_quota_through_chat(monkeypatch, tmp_path):
    engine = create_async_engine(f"sqlite+aiosqlite:///{tmp_path}/quota.db")

    async def setup():
        async with engine.begin() as conn:
            await conn.run_sync(Base.metadata.create_all)
        await engine.dispose()

    asyncio.run(setup())
    monkeypatch.setattr(chat_quota, "sessions", async_sessionmaker(engine))
    monkeypatch.setattr("app.api.routes.system.sessions", chat_quota.sessions)
    monkeypatch.setattr(settings, "chat_visitor_daily", 50)
    now = datetime(2026, 12, 31, 23, 59, 45, tzinfo=TZ)
    monkeypatch.setattr(
        chat, "datetime", SimpleNamespace(now=lambda tz: now, combine=datetime.combine)
    )
    monkeypatch.setattr(chat, "validate_scene", AsyncMock(return_value=object()))
    calls = []

    async def answer(*args, **kwargs):
        calls.append(1)
        yield chat.sse({"answer": ["ok"]})

    monkeypatch.setattr(chat, "answer_events", answer)
    body = dict(
        snapshot_id="405e895c-4084-48f4-bc77-d230117e37d2",
        day="2026-12-31",
        period="evening",
        forecast_model="GFS",
        question="晚霞怎么拍？",
    )
    with TestClient(app) as c:
        monkeypatch.setattr(app.state, "chat_model", object())
        c.get("/api/chat/examples")
        first = c.cookies[COOKIE]
        assert c.post("/api/chat", json=body | {"question": ""}).status_code == 422
        assert c.post("/api/chat", json=body).status_code == 200
        assert c.delete("/api/chat/memory").status_code == 204
        assert c.post("/api/chat", json=body | {"forecast_model": "ECMWF"}).status_code == 200
        for _ in range(48):
            assert c.post("/api/chat", json=body).status_code == 200
        rejected = c.post("/api/chat", json=body)
        assert rejected.status_code == 429 and "已提问 50 次" in rejected.json()["detail"]
        assert rejected.headers["Retry-After"] == "15" and len(calls) == 50
        assert c.cookies[COOKIE] == first
        assert c.get("/api/health").status_code == 200
        c.cookies.clear()
        # 两个浏览器在同一分钟累计超过 60 次，仍只检查各自的日次数。
        for _ in range(11):
            assert c.post("/api/chat", json=body).status_code == 200
        assert c.cookies[COOKIE] != first
        c.cookies.clear()
        c.cookies.set(COOKIE, first, domain="testserver.local")
        now += timedelta(seconds=15)
        assert c.post("/api/chat", json=body).status_code == 200
        assert c.cookies[COOKIE] == first and len(calls) == 62
    asyncio.run(engine.dispose())
