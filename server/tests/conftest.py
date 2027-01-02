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
