"""应用进程共享连接池，事务和会话由每次快照操作独立持有。"""

from sqlalchemy.ext.asyncio import async_sessionmaker, create_async_engine

from app.core.config import settings

# 连接借出前先探测是否存活，减少数据库重启后复用失效连接的情况。
engine = create_async_engine(settings.database_url, pool_pre_ping=True)
sessions = async_sessionmaker(engine, expire_on_commit=False)
