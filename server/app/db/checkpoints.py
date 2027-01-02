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


async def cleanup(pool: AsyncConnectionPool | None):
    from app.db.chat_memory import purge_memory
    from app.db.chat_quota import purge_questions
    from app.db.session import engine
    from app.db.snapshots import purge_snapshots
    from app.domain.astronomy import TZ

    while True:
        try:
            await purge_questions(datetime.now(TZ).date())
        except Exception as exc:
            logger.warning("quota_cleanup_failed type=%s", type(exc).__name__)
        if pool is not None:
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
async def _open_pool(*, migrate=False):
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
            if migrate:
                # 官方迁移含并发索引，需自动提交。多进程启动时只允许一个执行迁移。
                await conn.execute("SELECT pg_advisory_lock(742809122)")
                try:
                    await saver(conn).setup()
                    await AsyncPostgresStore(conn).setup()
                finally:
                    await conn.execute("SELECT pg_advisory_unlock(742809122)")
            else:
                # 按运行所需的表而非 Alembic 版本号检查，让兼容的旧镜像仍可启动。
                row = await (
                    await conn.execute(
                        """SELECT bool_and(to_regclass(name) IS NOT NULL) AS ready
                       FROM unnest(ARRAY['public.forecast_snapshots','shooting.chat_owners',
                         'shooting.chat_threads','shooting.checkpoints','shooting.store',
                         'ops.events','ops.dialogues']) AS tables(name)"""
                    )
                ).fetchone()
                if not row["ready"]:
                    raise RuntimeError("数据库未就绪，请先执行独立数据库迁移")
        yield pool


@asynccontextmanager
async def agent_pool():
    # 旧版计数的到期清理也适用于 SQLite。
    async with _open_pool() as pool:
        task = asyncio.create_task(cleanup(pool))
        try:
            yield pool
        finally:
            task.cancel()
            with suppress(asyncio.CancelledError):
                await task
