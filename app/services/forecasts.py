import asyncio
import logging
import time
from datetime import datetime
from uuid import uuid4

import httpx
from sqlalchemy import select

from app.config import settings
from app.domain.forecast import CITIES, TZ, VERSION, Snapshot
from app.infra import atlas, runs, weather
from app.infra.database import Record, sessions

logger = logging.getLogger(__name__)
locks = {city: asyncio.Lock() for city in CITIES}
# 仅在辅助来源更新失败时短暂复用旧快照，避免多人反复刷新同一地点。
_retry: dict[str, tuple[str, float]] = {}


async def by_id(key: str) -> Snapshot | None:
    async with sessions() as db:
        item = await db.get(Record, key)
        return Snapshot.model_validate(item.payload) if item else None


async def latest(city: str) -> Snapshot | None:
    async with sessions() as db:
        item = await db.scalar(
            select(Record).where(Record.city == city).order_by(Record.fetched_at.desc()).limit(1)
        )
        if item:
            snap = Snapshot.model_validate(item.payload)
            if snap.events[0].day == datetime.now(TZ).date() and snap.events[0].version == VERSION:
                return snap
    return None


async def forecast(city: str, client: httpx.AsyncClient, refresh: bool = False) -> dict:
    async for result in evaluate(city, client, refresh):
        if "snapshot" in result:
            return result
    raise RuntimeError("未生成预报")


def source_times(snap: Snapshot, batches: runs.Batches) -> None:
    """只补充本次响应，保留历史记录和已有的批次标注。"""
    if snap.cloud_at is None:
        # 旧版将云量和近地天气一起获取，部分旧记录仅有 PM2.5。
        snap.cloud_at = snap.fetched_at
        if any(
            any(
                v is not None
                for v in (
                    e.surface.visibility_m,
                    e.surface.fog,
                    e.surface.precipitation_probability,
                )
            )
            for e in snap.events
        ):
            snap.surface_at = snap.fetched_at
    if snap.frames:
        refs = batches.references(snap.cloud_at, snap.frames[0].air_at)
        for key, value in refs.items():
            snap.reference_runs.setdefault(key, value)


def needs_update(
    prev: Snapshot | None, batches: runs.Batches, now: datetime
) -> tuple[bool, bool, bool]:
    if not prev or not prev.frames:
        return True, True, True
    age = (now - prev.fetched_at).total_seconds()
    clouds = not batches.reusable(
        prev.cloud_at or prev.fetched_at, now, runs.CLOUD, settings.forecast_ttl
    )
    surface = (now - (prev.surface_at or prev.fetched_at)).total_seconds() >= settings.forecast_ttl
    air = not batches.reusable(prev.frames[0].air_at, now, runs.AIR, 3600)
    if prev.frames[0].air_at is None:
        air = age >= settings.forecast_ttl
    return clouds, surface, air


async def evaluate(city: str, client: httpx.AsyncClient, refresh: bool = False):
    """刷新时检查最新批次，不绕过来源缓存。"""
    yield {"stage": 1}
    async with locks[city]:
        yield {"stage": 2}
        prev, batches = await asyncio.gather(latest(city), runs.current(client))
        now = datetime.now(TZ)
        if prev and prev.events[0].day != now.date():
            prev = None
        if prev:
            source_times(prev, batches)
        cloud_due, surface_due, air_due = needs_update(prev, batches, now)
        if prev and not (cloud_due or surface_due or air_due):
            yield {"snapshot": prev, "status": "cache"}
            return
        if prev and not cloud_due:
            failed_id, retry_at = _retry.get(city, ("", 0))
            if prev.id == failed_id and time.monotonic() < retry_at:
                yield {"snapshot": prev, "status": "stale"}
                return
        yield {"stage": 3}
        coords = CITIES[city]
        try:
            data, local = None, None
            if cloud_due and surface_due:
                data = await weather.request(client, *coords)
                local = data.get("surface")
            elif cloud_due:
                data = await weather.clouds(client, *coords)
            elif surface_due:
                local = await weather.surface(client, *coords)
            yield {"stage": 4}
            if data is not None:
                snap = Snapshot(
                    id=str(uuid4()),
                    city=city,
                    fetched_at=now,
                    cloud_at=now,
                    grid=(data["latitude"], data["longitude"]),
                    events=weather.events(city, now, data),
                )
                if prev:
                    snap.frames = prev.frames
                    snap.surface_at = prev.surface_at
                    for new, old in zip(snap.events, prev.events, strict=True):
                        if not surface_due:
                            new.surface = old.surface.model_copy()
                        new.surface.pm2_5 = old.surface.pm2_5
                        new.aod, new.sunward_pm2_5 = old.aod, old.sunward_pm2_5
            else:
                assert prev is not None
                snap = prev.model_copy(deep=True)
                snap.cloud_at = prev.cloud_at or prev.fetched_at
                snap.id, snap.fetched_at = str(uuid4()), now
            if surface_due:
                snap.surface_at = now if local else None
                if not cloud_due:
                    for event in snap.events:
                        pm = event.surface.pm2_5
                        event.surface = weather.surface_at(local or {}, event)
                        event.surface.pm2_5 = pm
        except (httpx.HTTPError, KeyError, ValueError, TypeError) as exc:
            logger.warning("weather_unavailable city=%s error=%s", city, type(exc).__name__)
            if prev and prev.frames and (now - prev.fetched_at).total_seconds() < 7200:
                yield {"snapshot": prev, "status": "stale"}
                return
            yield {
                "snapshot": Snapshot(
                    id="",
                    city=city,
                    fetched_at=now,
                    grid=coords,
                    events=weather.events(city, now, None),
                ),
                "status": "unavailable",
            }
            return
        yield {"stage": 5}
        if air_due:
            snap.frames = await atlas.build(client, city, snap.events)
        # 部分来源单独更新失败时，不能把旧预报的时间改成当前时间。
        if (
            prev
            and not cloud_due
            and not (surface_due and snap.surface_at or air_due and snap.frames[0].air_at)
        ):
            _retry[city] = (prev.id, time.monotonic() + 60)
            yield {"snapshot": prev, "status": "stale"}
            return
        _retry.pop(city, None)
        snap.reference_runs = batches.references(snap.cloud_at or now, snap.frames[0].air_at)
        if prev:
            for key, value in prev.reference_runs.items():
                if not (air_due if key == "CAMS" else cloud_due):
                    snap.reference_runs.setdefault(key, value)
        yield {"stage": 6}
        async with sessions.begin() as db:
            db.add(
                Record(id=snap.id, city=city, fetched_at=now, payload=snap.model_dump(mode="json"))
            )
    yield {"snapshot": snap, "status": "live"}
