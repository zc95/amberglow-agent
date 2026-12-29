import asyncio

from alembic import context

from app.db.models import Base
from app.db.session import engine


def migrate(connection):
    # 仅在 PostgreSQL 上比较知识库表，避免给 SQLite 生成向量字段。
    metadata = [Base.metadata]
    if connection.dialect.name == "postgresql":
        from app.db.knowledge import KnowledgeBase

        metadata.append(KnowledgeBase.metadata)
    context.configure(connection=connection, target_metadata=metadata, compare_type=True)
    with context.begin_transaction():
        context.run_migrations()


async def main():
    async with engine.connect() as conn:
        await conn.run_sync(migrate)
    await engine.dispose()


asyncio.run(main())
