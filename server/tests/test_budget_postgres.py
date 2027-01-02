"""同一数据库的并发预扣与跨日结算。只在一次性 schema 写入。"""

import asyncio
import os
from datetime import datetime, timedelta
from uuid import uuid4

import pytest
from sqlalchemy import text
from sqlalchemy.ext.asyncio import async_sessionmaker, create_async_engine

from app.agent import harness
from app.core.config import settings
from app.db.models import ChatSpend
from app.domain.astronomy import TZ


def test_postgres_last_reservation(monkeypatch):
    url = os.getenv("RAG_TEST_DATABASE_URL")
    if not url:
        pytest.skip("需要隔离 PostgreSQL 测试库")

    async def run():
        schema = "budget_test_" + uuid4().hex
        engine = create_async_engine(url, connect_args={"options": f"-c search_path={schema}"})
        sessions = async_sessionmaker(engine)
        monkeypatch.setattr(harness, "sessions", sessions)
        assert settings.chat_daily_cny == 10
        day = datetime.now(TZ).date()
        try:
            async with engine.begin() as c:
                await c.execute(text(f"CREATE SCHEMA {schema}"))
                await c.run_sync(ChatSpend.__table__.create)
            ceiling = harness.cost(4098, 1024)
            await harness.reserve(day, 10_000_000_000 - ceiling)

            async def ask():
                async with harness.measure_model("answer", [], 1024):
                    return True

            results = await asyncio.gather(*(ask() for _ in range(20)), return_exceptions=True)
            assert results.count(True) == 1
            assert sum(isinstance(r, harness.BudgetExceeded) for r in results) == 19
            with pytest.raises(harness.BudgetExceeded):
                async with harness.measure_model("memory", [], 256):
                    pytest.fail("额度耗尽后不应继续压缩记忆")
            tomorrow = day + timedelta(days=1)
            await harness.reserve(tomorrow, 1)
            async with sessions() as db:
                assert (await db.get(ChatSpend, day)).nano == 10_000_000_000
                assert (await db.get(ChatSpend, tomorrow)).nano == 1
        finally:
            async with engine.begin() as c:
                await c.execute(text(f"DROP SCHEMA IF EXISTS {schema} CASCADE"))
            await engine.dispose()

    asyncio.run(run())
