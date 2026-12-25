"""按 ID 还原指定快照；复用最新预报时另行检查北京时间日期和算法版本。"""

from datetime import datetime

from sqlalchemy import select

from app.db.models import ForecastSnapshot
from app.db.session import sessions
from app.domain.astronomy import TZ
from app.domain.forecast import VERSION, Snapshot


# key：要读取的快照唯一标识。
async def by_id(key: str) -> Snapshot | None:
    async with sessions() as db:
        item = await db.get(ForecastSnapshot, key)
        return Snapshot.model_validate(item.payload) if item else None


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
                id=snap.id, city=city, fetched_at=now, payload=snap.model_dump(mode="json")
            )
        )
