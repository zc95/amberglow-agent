"""按 ID 还原指定快照；复用最新预报时另行检查北京时间日期和算法版本。"""

from datetime import datetime, timedelta
from uuid import uuid4

from sqlalchemy import delete, select

from app.db.models import ForecastSnapshot
from app.db.session import sessions
from app.domain.astronomy import TZ
from app.domain.forecast import VERSION, Snapshot


# key：要读取的快照唯一标识。
async def by_id(key: str) -> Snapshot | None:
    async with sessions() as db:
        item = await db.get(ForecastSnapshot, key)
        # 无云量的内部记录仅供按城市刷新使用，不开放给地图和助手。
        if not item or not item.payload.get("id"):
            return None
        return Snapshot.model_validate(item.payload)


# city：地点目录中已校验的城市或区县查询键。
async def latest(city: str) -> Snapshot | None:
    async with sessions() as db:
        item = await db.scalar(
            select(ForecastSnapshot)
            .where(ForecastSnapshot.city == city)
            .order_by(ForecastSnapshot.fetched_at.desc())
            .limit(1)
        )
        if item:
            snap = Snapshot.model_validate(item.payload)
            # 跨日会改变场次下标，算法版本变化也会改变评分。两种情况都需要重新生成。
            if snap.events[0].day == datetime.now(TZ).date() and snap.events[0].version == VERSION:
                return snap
    return None


# snap：要处理的预报快照对象。
# city：地点目录中已校验的城市或区县查询键。
# now：用于判断日期和缓存时效的当前时间。
async def save(snap: Snapshot, city: str, now: datetime) -> None:
    # 新快照追加写入，旧对话仍可按原 ID 回查。退出事务块时自动提交或回滚。
    async with sessions.begin() as db:
        db.add(
            ForecastSnapshot(
                # 无云量时只分配内部主键，响应与 payload 中的快照 ID 均保持为空。
                id=snap.id or str(uuid4()),
                city=city,
                fetched_at=now,
                payload=snap.model_dump(mode="json", exclude_computed_fields=True),
            )
        )


async def purge_snapshots(conn, now: datetime, days: int, batch_size: int = 500) -> int:
    """只删超过保留期的预报，分批提交，给正常请求留出连接。"""
    cutoff = now - timedelta(days=days)
    stale = (
        select(ForecastSnapshot.id)
        .where(ForecastSnapshot.fetched_at < cutoff)
        .order_by(ForecastSnapshot.fetched_at, ForecastSnapshot.id)
        .limit(batch_size)
    )
    result = await conn.execute(delete(ForecastSnapshot).where(ForecastSnapshot.id.in_(stale)))
    return result.rowcount
