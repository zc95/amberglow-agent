import asyncio
from datetime import date
from unittest.mock import AsyncMock

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import select
from sqlalchemy.ext.asyncio import async_sessionmaker, create_async_engine

from app.agent import harness
from app.api.chat_guard import MAX_BODY, ChatGuard
from app.core.config import settings
from app.db.models import Base, ChatSpend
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


def test_concurrency_release_and_rate(monkeypatch):
    async def run():
        entered = asyncio.Event()

        async def blocked(scope, receive, send):
            entered.set()
            await asyncio.Event().wait()

        guard = ChatGuard(blocked)
        scope = {"type": "http", "method": "POST", "path": "/api/chat"}
        send = AsyncMock()
        task = asyncio.create_task(guard(scope, None, send))
        await entered.wait()
        await guard(scope, None, send)
        assert send.await_args_list[0].args[0]["status"] == 429
        task.cancel()
        with pytest.raises(asyncio.CancelledError):
            await task
        assert guard.active == 0
        monkeypatch.setattr(settings, "chat_per_minute", 1)
        await guard(scope, None, send)
        assert send.await_args_list[-2].args[0]["status"] == 429

    monkeypatch.setattr(settings, "chat_concurrent", 1)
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
    missing = client.get(probe)
    assert missing.status_code == 503 and "private" not in missing.text
    assert client.get(probe).status_code == 503
    assert client.get(probe).json() == dict(
        ok=True, release=7, documents=2, rerank=settings.rag_rerank
    )
    assert search.await_args.kwargs["document_ids"] == (2, 9)
