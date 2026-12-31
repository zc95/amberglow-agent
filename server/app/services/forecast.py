"""按城市串行检查缓存和刷新来源，同一批数据供整份预报的所有场次复用。"""

import asyncio
import logging
import time
from datetime import datetime, timedelta
from typing import NamedTuple
from uuid import uuid4

import httpx

from app.core.config import settings
from app.db import snapshots
from app.domain.astronomy import TZ
from app.domain.forecast import FALLBACK_LIMIT, Snapshot, Surface
from app.domain.places import CITIES
from app.infrastructure import atlas, runs, weather

logger = logging.getLogger(__name__)
locks = {city: asyncio.Lock() for city in CITIES}
# 仅在辅助来源更新失败时短暂复用旧快照，避免多人反复刷新同一地点。
_retry: dict[str, tuple[str, float, list[str]]] = {}


class Update(NamedTuple):
    cloud: bool
    surface: bool
    air: bool


# snap：要处理的预报快照对象。
# batches：最近检查到的上游模式发布批次。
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


# prev：该地点上一次保存的快照，首次查询时为空。
# batches：最近检查到的上游模式发布批次。
# now：用于判断日期和缓存时效的当前时间。
def needs_update(prev: Snapshot | None, batches: runs.Batches, now: datetime) -> Update:
    if not prev or not prev.frames:
        return Update(True, True, True)
    age = (now - prev.fetched_at).total_seconds()
    # 云量、近地天气和空气质量独立更新，不能用快照的写入时间代替各自的数据时间。
    clouds = not batches.reusable(
        prev.cloud_at or prev.fetched_at, now, runs.CLOUD, settings.forecast_ttl
    )
    surface = (now - (prev.surface_at or prev.fetched_at)).total_seconds() >= settings.forecast_ttl
    air = not batches.reusable(prev.frames[0].air_at, now, runs.AIR, 3600)
    if prev.frames[0].air_at is None:
        air = age >= settings.forecast_ttl
    return Update(
        clouds or "cloud" in prev.stale_sources,
        surface or "surface" in prev.stale_sources,
        air or "air" in prev.stale_sources,
    )


def recent(stamp: datetime | None, now: datetime) -> bool:
    return stamp is not None and timedelta(0) <= now - stamp < FALLBACK_LIMIT


def fallback(city, prev, now, due: Update | None = None, local=None):
    if due is None:
        due = Update(True, True, True)
    # 云量取数失败时不能整份沿用。PM2.5 虽在 Surface 中，时效随空气质量。
    if prev and prev.frames and recent(prev.cloud_at, now):
        snap = prev.model_copy(deep=True)
        if local or not recent(snap.surface_at, now):
            snap.surface_at = now if local else None
            if local:
                snap.fetched_at = now
            for event in snap.events:
                ground = weather.surface_at(local, event) if local else Surface()
                ground.pm2_5 = event.surface.pm2_5
                event.surface = ground
        if not recent(snap.frames[0].air_at, now):
            snap.reference_runs.pop("CAMS", None)
            for frame in snap.frames:
                frame.air_at = None
            for event in snap.events:
                event.aod = event.surface.pm2_5 = None
        snap.stale_sources = []
        if due.cloud:
            snap.stale_sources.append("cloud")
        if due.surface and not local and snap.surface_at:
            snap.stale_sources.append("surface")
        if due.air and snap.frames[0].air_at:
            snap.stale_sources.append("air")
        if snap != prev:
            snap.id = str(uuid4())
        return {"snapshot": snap, "status": "stale"}
    events = weather.events(city, now, None)
    if local:
        for event in events:
            event.surface = weather.surface_at(local, event)
    return {
        "snapshot": Snapshot(
            id="",
            city=city,
            fetched_at=now,
            surface_at=now if local else None,
            grid=CITIES[city],
            events=events,
        ),
        "status": "unavailable",
    }


async def fetch_weather(client, city, due: Update):
    coords = CITIES[city]
    if due.cloud and due.surface:
        data = await weather.request(client, *coords)
        return data, data.get("surface")
    if due.cloud:
        return await weather.clouds(client, *coords), None
    return None, await weather.surface(client, *coords) if due.surface else None


def prepare_snapshot(city, now, prev, due, data, local):
    if due.cloud:
        if not isinstance(data, dict) or not isinstance(data.get("hourly"), dict):
            raise ValueError("缺少逐时云量")
        snap = Snapshot(
            id=str(uuid4()),
            city=city,
            fetched_at=now,
            cloud_at=now,
            grid=(data["latitude"], data["longitude"]),
            events=weather.events(city, now, data),
        )
    else:
        snap = prev.model_copy(deep=True)
        snap.id, snap.fetched_at = str(uuid4()), now
    snap.stale_sources = []
    reuse_surface = prev and (not due.surface or (not local and recent(prev.surface_at, now)))
    if reuse_surface:
        snap.surface_at = prev.surface_at
        if due.surface:
            snap.stale_sources.append("surface")
        for new, old in zip(snap.events, prev.events, strict=True):
            new.surface = old.surface.model_copy()
    else:
        snap.surface_at = now if local else None
        if not due.cloud:
            for event in snap.events:
                event.surface = weather.surface_at(local or {}, event)
    return snap


async def update_atmosphere(client, snap, prev, due: Update):
    if due.cloud and due.air:
        snap.frames, _ = await asyncio.gather(
            atlas.build(client, snap.city, snap.events),
            atlas.sunward(client, snap.city, snap.events),
        )
    elif due.cloud:
        await atlas.sunward(client, snap.city, snap.events)
    elif due.air:
        snap.frames = await atlas.build(client, snap.city, snap.events)
    if not prev or not prev.frames:
        return
    # PM2.5 和 AOD 均来自空气质量接口，与近地天气独立。
    if due.air:
        if snap.frames[0].air_at or not recent(prev.frames[0].air_at, snap.fetched_at):
            return
        snap.stale_sources.append("air")
    snap.frames = prev.frames
    for new, old in zip(snap.events, prev.events, strict=True):
        new.aod = old.aod
        new.surface.pm2_5 = old.surface.pm2_5


def update_references(snap, prev, batches):
    snap.reference_runs = batches.references(snap.cloud_at, snap.frames[0].air_at)
    if prev and prev.frames:
        for key, value in prev.reference_runs.items():
            unchanged = (
                snap.frames[0].air_at == prev.frames[0].air_at
                if key == "CAMS"
                else snap.cloud_at == prev.cloud_at
            )
            if unchanged:
                snap.reference_runs.setdefault(key, value)


def cached_result(city, prev, due, now):
    if not prev:
        return None
    if not any(due):
        return {"snapshot": prev, "status": "cache"}
    failed_id, retry_at, failed = _retry.get(city, ("", 0, []))
    if due.cloud or failed_id != prev.id or time.monotonic() >= retry_at:
        return None
    if (due.surface and "surface" not in failed) or (due.air and "air" not in failed):
        return None
    stamps = {"surface": prev.surface_at, "air": prev.frames[0].air_at}
    if any(stamps[k] and not recent(stamps[k], now) for k in failed):
        return None
    return {"snapshot": prev, "status": "stale"}


async def save_result(snap, prev, due, batches):
    city = snap.city
    failed = list(snap.stale_sources)
    if due.surface and not snap.surface_at:
        failed.append("surface")
    if due.air and not snap.frames[0].air_at:
        failed.append("air")
    # 页面和助手按同一 ID 读取。仅时效标记变化时保留取数时间，另存一个版本。
    same_data = (
        not due.cloud
        and snap.surface_at == prev.surface_at
        and snap.frames[0].air_at == prev.frames[0].air_at
    )
    saved_at = snap.fetched_at
    if same_data:
        snap.fetched_at = prev.fetched_at
    if same_data and snap.stale_sources == prev.stale_sources:
        snap = prev
    else:
        update_references(snap, prev, batches)
        await snapshots.save(snap, city, saved_at)
    if failed:
        _retry[city] = (snap.id, time.monotonic() + 60, failed)
    else:
        _retry.pop(city, None)
    return {"snapshot": snap, "status": "stale" if same_data else "live"}


async def evaluate(city: str, client: httpx.AsyncClient):
    """同城请求在锁内重读缓存。各来源分别判断时效，成功落库再返回 ID。"""
    yield {"stage": 1}
    async with locks[city]:
        yield {"stage": 2}
        prev, batches = await asyncio.gather(snapshots.latest(city), runs.current(client))
        now = datetime.now(TZ)
        if prev and prev.events[0].day != now.date():
            prev = None
        if prev:
            source_times(prev, batches)
        due = needs_update(prev, batches, now)
        if result := cached_result(city, prev, due, now):
            yield result
            return
        yield {"stage": 3}
        local = None
        try:
            data, local = await fetch_weather(client, city, due)
            yield {"stage": 4}
            snap = prepare_snapshot(city, now, prev, due, data, local)
        except (
            httpx.HTTPError,
            KeyError,
            ValueError,
            TypeError,
            AttributeError,
            IndexError,
        ) as exc:
            logger.warning("weather_unavailable city=%s error=%s", city, type(exc).__name__)
            result = fallback(city, prev, now, due, local)
            snap = result["snapshot"]
            if prev and snap.id and snap.id != prev.id:
                await snapshots.save(snap, city, now)
            yield result
            return
        yield {"stage": 5}
        await update_atmosphere(client, snap, prev, due)
        yield {"stage": 6}
        result = await save_result(snap, prev, due, batches)
    yield result
