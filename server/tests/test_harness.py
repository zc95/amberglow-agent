import asyncio
from datetime import datetime, timedelta
from unittest.mock import AsyncMock

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import select
from sqlalchemy.ext.asyncio import async_sessionmaker, create_async_engine

from app.agent import harness
from app.api.chat_guard import MAX_BODY
from app.api.identity import COOKIE
from app.api.routes import chat
from app.core.config import settings
from app.db.models import Base, ChatSpend, ChatVisitorUsage
from app.domain.astronomy import TZ
from app.main import app


def test_chat_body_limit():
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


def test_daily_budget_settles_known_and_keeps_unknown_usage(monkeypatch, tmp_path):
    async def run():
        engine = create_async_engine(f"sqlite+aiosqlite:///{tmp_path}/budget.db")
        async with engine.begin() as conn:
            await conn.run_sync(Base.metadata.create_all)
        sessions = async_sessionmaker(engine)
        monkeypatch.setattr(harness, "sessions", sessions)
        monkeypatch.setattr(settings, "environment", "production")
        # 即使旧版已累计 5 元，新的模型调用仍能执行并记账。
        day = datetime.now(TZ).date()
        async with sessions.begin() as db:
            db.add(ChatSpend(day=day, nano=5_000_000_000))
        trace = harness.Trace()
        harness.current.set(trace)
        async with harness.measure_model("answer", [], 1024) as row:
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
            async with harness.measure_model("memory", [], 256):
                raise TimeoutError
        assert trace.report()["cost_nano"] is None and trace.report()["tokens"] is None
        async with sessions() as db:
            assert sum(
                (await db.scalars(select(ChatSpend.nano))).all()
            ) == 5_000_200_800 + harness.cost(4098, 256)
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


def test_no_per_visitor_daily_count_limit(monkeypatch, tmp_path):
    engine = create_async_engine(f"sqlite+aiosqlite:///{tmp_path}/quota.db")

    async def setup():
        async with engine.begin() as conn:
            await conn.run_sync(Base.metadata.create_all)
        await engine.dispose()

    asyncio.run(setup())
    sessions = async_sessionmaker(engine)
    monkeypatch.setattr("app.api.routes.system.sessions", sessions)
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
        for _ in range(49):
            assert c.post("/api/chat", json=body).status_code == 200
        assert c.cookies[COOKIE] == first and len(calls) == 51
        assert c.get("/api/health").status_code == 200

    async def check_no_quota():
        async with sessions() as db:
            assert await db.scalar(select(ChatVisitorUsage)) is None
        await engine.dispose()

    asyncio.run(check_no_quota())


def test_shared_budget_race_rollover_and_weather(monkeypatch, tmp_path):
    from app.infrastructure import atlas, weather
    from tests.forecast_stream import read_forecast
    from tests.test_api import sample, sample_batch

    engine = create_async_engine(f"sqlite+aiosqlite:///{tmp_path}/budget.db")
    sessions = async_sessionmaker(engine)
    monkeypatch.setattr(harness, "sessions", sessions)
    day = datetime.now(TZ).date()
    assert settings.chat_daily_cny == 10

    async def run():
        async with engine.begin() as conn:
            await conn.run_sync(Base.metadata.create_all)
        # 两个调用争用最后一笔额度。只有一个能进入模型代码。
        ceiling = harness.cost(4098, 1024)
        await harness.reserve(day, 10_000_000_000 - ceiling)

        async def ask():
            async with harness.measure_model("answer", [], 1024):
                await asyncio.sleep(0)
                return True

        results = await asyncio.gather(ask(), ask(), return_exceptions=True)
        assert results.count(True) == 1
        assert sum(isinstance(r, harness.BudgetExceeded) for r in results) == 1
        for kind in ("answer", "memory"):
            with pytest.raises(harness.BudgetExceeded):
                async with harness.measure_model(kind, [], 256):
                    pytest.fail("不能发送上游请求")
        await harness.reserve(day + timedelta(days=1), 1)
        async with sessions() as db:
            assert (await db.get(ChatSpend, day)).nano == 10_000_000_000
            assert (await db.get(ChatSpend, day + timedelta(days=1))).nano == 1
        await engine.dispose()

    asyncio.run(run())
    # 真实的天气路由配合离线天气样本；预算用尽仍能完成预报。
    monkeypatch.setattr(weather, "surface", sample)
    monkeypatch.setattr(weather, "clouds", sample)
    monkeypatch.setattr(atlas, "batch", sample_batch)
    monkeypatch.setattr("app.db.snapshots.sessions", sessions)
    with TestClient(app) as c:
        result = read_forecast(c, "/api/forecast/苏州")
        assert result["status"] == "live"
        assert c.get(f"/api/maps/{result['snapshot']['id']}").status_code == 200
    asyncio.run(engine.dispose())


def test_no_call_when_budget_ledger_unavailable(monkeypatch, tmp_path):
    async def run():
        engine = create_async_engine(f"sqlite+aiosqlite:///{tmp_path}/no_ledger.db")
        monkeypatch.setattr(harness, "sessions", async_sessionmaker(engine))
        with pytest.raises(harness.BudgetUnavailable):
            async with harness.measure_model("answer", [], 1024):
                pytest.fail("未成功预扣不能调用模型")
        await engine.dispose()

    asyncio.run(run())
