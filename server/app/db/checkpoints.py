"""聊天记忆使用 PostgreSQL 连接池、检查点和会话锁。"""

import asyncio
import logging
from contextlib import asynccontextmanager, suppress
from datetime import datetime

from langgraph.checkpoint.postgres.aio import AsyncPostgresSaver
from langgraph.checkpoint.serde.jsonplus import JsonPlusSerializer
from langgraph.store.postgres.aio import AsyncPostgresStore
from psycopg.rows import dict_row
from psycopg_pool import AsyncConnectionPool
from sqlalchemy.engine import make_url

from app.core.config import settings

logger = logging.getLogger(__name__)


def saver(conn):
    return AsyncPostgresSaver(conn, serde=JsonPlusSerializer(allowed_msgpack_modules=[]))


async def lock_owner(conn, owner):
    # 同一会话的清空、创建、修改串行，其他会话可并发处理。
    await conn.execute("SELECT pg_advisory_xact_lock(hashtextextended(%s,0))", (owner,))


async def cleanup(pool: AsyncConnectionPool):
    from app.db.chat_memory import purge_memory
    from app.db.session import engine
    from app.db.snapshots import purge_snapshots
    from app.domain.astronomy import TZ

    while True:
        try:
            await purge_memory(pool)
        except Exception as exc:
            logger.warning("agent_cleanup_failed type=%s", type(exc).__name__)
        if settings.environment == "production":
            try:
                async with engine.begin() as conn:
                    await purge_snapshots(conn, datetime.now(TZ), settings.snapshot_retention_days)
            except Exception as exc:
                logger.warning("snapshot_cleanup_failed type=%s", type(exc).__name__)
        await asyncio.sleep(900)


@asynccontextmanager
async def agent_pool():
    url = make_url(settings.database_url)
    if url.get_backend_name() != "postgresql":
        yield None
        return
    dsn = url.set(drivername="postgresql").render_as_string(hide_password=False)
    async with AsyncConnectionPool(
        dsn,
        min_size=1,
        max_size=5,
        timeout=5,
        open=False,
        kwargs={
            "autocommit": True,
            "row_factory": dict_row,
            "prepare_threshold": 0,
            "options": "-c search_path=shooting",
        },
    ) as pool:
        async with pool.connection() as conn:
            # 官方迁移含并发索引，需自动提交。多进程启动时只允许一个执行迁移。
            await conn.execute("SELECT pg_advisory_lock(742809122)")
            try:
                await saver(conn).setup()
                await AsyncPostgresStore(conn).setup()
            finally:
                await conn.execute("SELECT pg_advisory_unlock(742809122)")
        task = asyncio.create_task(cleanup(pool))
        try:
            yield pool
        finally:
            task.cancel()
            with suppress(asyncio.CancelledError):
                await task
