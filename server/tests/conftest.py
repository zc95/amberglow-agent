import os
from tempfile import TemporaryDirectory

_temp = TemporaryDirectory()
# 应用模块在导入时创建配置和数据库引擎，必须先设置临时库。
os.environ.update(
    DATABASE_URL=f"sqlite+aiosqlite:///{_temp.name}/test.db",
    ENVIRONMENT="local",
    OPERATIONS_ENABLED="false",
    OPERATIONS_ARCHIVE_ENABLED="false",
    OPERATIONS_IP_KEY="",
    OPERATIONS_IP_PUBLIC_KEY="",
    CHAT_DAILY_CNY="10",
    DEEPSEEK_API_KEY="",
)

import pytest  # noqa: E402


@pytest.fixture(autouse=True)
def offline_batches(monkeypatch):
    from app.infrastructure import runs

    async def offline(client):
        return runs.Batches({})

    monkeypatch.setattr(runs, "current", offline)


@pytest.fixture(scope="session", autouse=True)
def budget_schema():
    """独立执行模型测试时也要有临时账本，和应用实际启动一样。"""
    import asyncio

    from app.db.models import ChatSpend
    from app.db.session import engine

    async def setup():
        async with engine.begin() as conn:
            await conn.run_sync(lambda c: ChatSpend.__table__.create(c, checkfirst=True))
        await engine.dispose()

    asyncio.run(setup())


@pytest.fixture
def isolated_snapshots(monkeypatch, tmp_path):
    import asyncio

    from sqlalchemy.ext.asyncio import async_sessionmaker, create_async_engine
    from sqlalchemy.pool import NullPool

    from app.db import snapshots
    from app.db.models import ForecastSnapshot
    from app.services import forecast

    monkeypatch.setattr(forecast, "_retry", {})
    # 每例独立的快照表，真实提交和回读，不依赖其他用例的时间或顺序。
    engine = create_async_engine(f"sqlite+aiosqlite:///{tmp_path}/weather.db", poolclass=NullPool)

    async def setup():
        async with engine.begin() as conn:
            await conn.run_sync(ForecastSnapshot.__table__.create)

    asyncio.run(setup())
    monkeypatch.setattr(snapshots, "sessions", async_sessionmaker(engine))
