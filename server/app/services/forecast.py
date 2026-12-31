"""协调同一地点的刷新任务。每次刷新只合并、发布一份供网页和助手共用的结果。"""

import asyncio
import logging
import time
from datetime import datetime
from uuid import uuid4

import httpx

from app.db import snapshots
from app.domain.astronomy import TZ
from app.domain.forecast import Snapshot
from app.domain.places import CITIES
from app.infrastructure import atlas, runs, weather
from app.services.forecast_cache import (
    Refresh,
    Update,
    air_time,
    assemble,
    complete_air,
    needs_update,
    surface_only,
)

logger = logging.getLogger(__name__)
# 只有辅助来源失败时短暂退避。绑定具体快照，不能阻塞其他来源的更新或跨过回退截止时间。
_retry: dict[str, tuple[str, float, set[str]]] = {}
RETRY_SECONDS = 60


def source_times(snap: Snapshot, batches: runs.Batches) -> None:
    """只补充本次响应，保留历史记录和已有的批次标注。"""
    if not snap.id:
        # 内部记录没有云量，不能把入库时间补成云量取数时间。
        return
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


async def fetch_weather(client: httpx.AsyncClient, city: str, due: Update):
    """单独记录每个来源完成的时刻。一个来源超时不改变另一个的取数时间。"""

    async def read(source, required):
        if not required:
            return None, {}
        try:
            data = await source(client, *CITIES[city])
            if isinstance(data, dict) and data:
                return datetime.now(TZ), data
        except (httpx.HTTPError, ValueError) as exc:
            logger.warning("weather_unavailable city=%s error=%s", city, type(exc).__name__)
        return None, {}

    return await asyncio.gather(read(weather.clouds, due.cloud), read(weather.surface, due.surface))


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


def cached_result(prev: Snapshot | None, due: Update, now: datetime):
    if not prev or not prev.id or due.cloud:
        return None
    if prev.stale_until is not None and now >= prev.stale_until:
        return None
    if any(due):
        key, retry_at, failed = _retry.get(prev.city, ("", 0, set()))
        if key != prev.id or time.monotonic() >= retry_at:
            return None
        if (due.surface and "surface" not in failed) or (due.air and "air" not in failed):
            return None
    return {"snapshot": prev, "status": "stale" if prev.stale_sources else "cache"}


def cloud_snapshot(city: str, at: datetime, data: dict) -> Snapshot:
    return Snapshot(
        id="",
        city=city,
        fetched_at=at,
        cloud_at=at,
        grid=(data["latitude"], data["longitude"]),
        events=weather.events(city, at, data),
    )


async def collect(client, city, due, prev, progress) -> Refresh:
    (cloud_at, data), (surface_at, local) = await fetch_weather(client, city, due)
    progress(4)
    update = Refresh(city, due, datetime.now(TZ), surface_at=surface_at, surface=local)
    if cloud_at:
        try:
            update.cloud = cloud_snapshot(city, cloud_at, data)
        except (KeyError, ValueError, TypeError, AttributeError, IndexError) as exc:
            logger.warning("invalid_cloud city=%s error=%s", city, type(exc).__name__)

    progress(5)
    base = update.cloud_base(prev, update.fetched_at)
    if base:
        # 只有当前轮次的云量需要补采方向格。空气质量独立更新，不能修改历史场次。
        async def read_air():
            events = [e.model_copy(deep=True) for e in base.events]
            frames = await atlas.build(client, city, events)
            update.air_at = frames[0].air_at
            for event in events:
                fields = {"aod": event.aod, "pm2_5": event.surface.pm2_5}
                update.air[event.valid_at] = {k: v for k, v in fields.items() if v is not None}

        async with asyncio.TaskGroup() as tasks:
            if due.air:
                tasks.create_task(read_air())
            if update.cloud:
                tasks.create_task(atlas.sunward(client, city, update.cloud.events))
    progress(6)
    return update


async def publish(prev: Snapshot | None, update: Refresh, batches: runs.Batches):
    city = update.city
    # 以外部请求结束后的时间判断回退。落库过程中跨过截止线时，仅重算合并，不重发上游请求。
    while True:
        now = datetime.now(TZ)
        if now.date() != update.fetched_at.date():
            return None
        snap = assemble(prev, update, now)
        if snap.cloud_at:
            update_references(snap, prev, batches)
            snap.id = prev.id if prev else ""
            if snap != prev:
                snap.id = str(uuid4())
                await snapshots.save(snap, city, now)
        elif (snap.surface_at and (not prev or snap.surface_at != prev.surface_at)) or (
            update.air_at and update.air_at != air_time(prev)
        ):
            # 两个辅助来源独立持久化，空 ID 不对地图或助手开放。
            await snapshots.save(snap, city, now)
        deadline = snap.stale_until
        if deadline is None or datetime.now(TZ) < deadline:
            break

    failed = set(snap.stale_sources)
    if not snap.surface_at:
        failed.add("surface")
    if not complete_air(snap):
        failed.add("air")
    if snap.id and failed:
        _retry[city] = (snap.id, time.monotonic() + RETRY_SECONDS, failed)
    else:
        _retry.pop(city, None)

    if not snap.id:
        snap = surface_only(snap)
        status = "unavailable"
    elif "cloud" in failed or (prev and snap.fetched_at == prev.fetched_at and failed):
        status = "stale"
    else:
        status = "live"
    return {"snapshot": snap, "status": status}


async def refresh(city: str, client: httpx.AsyncClient, progress):
    progress(2)
    prev, batches = await asyncio.gather(snapshots.latest(city), runs.current(client))
    now = datetime.now(TZ)
    if prev and prev.events[0].day != now.date():
        prev = None
    if prev:
        source_times(prev, batches)
    due = needs_update(prev, batches, now)
    if result := cached_result(prev, due, now):
        return result
    progress(3)
    update = await collect(client, city, due, prev, progress)
    # 跨北京时间零点后，必须使用新日期重新对齐四个场次。
    if update.fetched_at.date() == now.date():
        result = await publish(prev, update, batches)
        if result is not None and datetime.now(TZ).date() == now.date():
            return result
    update = await collect(client, city, Update(True, True, True), None, progress)
    return await publish(None, update, batches)


class Flight:
    """每个地点共享一个正在运行的任务。进度单调递增，订阅者取消不影响其他人。"""

    def __init__(self, city: str, client: httpx.AsyncClient):
        self.city = city
        self.stage = 1
        self.changed = asyncio.Event()
        self.task = asyncio.create_task(refresh(city, client, self.advance))
        self.task.add_done_callback(self.finish)

    def advance(self, stage: int):
        self.stage = max(self.stage, stage)
        self.changed.set()
        self.changed = asyncio.Event()

    def finish(self, task: asyncio.Task):
        if _flights.get(self.city) is self:
            del _flights[self.city]
        self.changed.set()
        # 最后一位订阅者也可能已经断开，仍要记录未预期的任务异常。
        if not task.cancelled() and (error := task.exception()):
            logger.error("forecast_failed city=%s", self.city, exc_info=error)


_flights: dict[str, Flight] = {}


async def evaluate(city: str, client: httpx.AsyncClient):
    """同一事件循环中，查找和注册任务之间没有 await，成功和降级结果都只计算一次。"""
    flight = _flights.get(city)
    if not flight or flight.task.done():
        flight = _flights[city] = Flight(city, client)
    seen = 0
    while True:
        while seen < flight.stage:
            seen += 1
            yield {"stage": seen}
        if flight.task.done():
            yield flight.task.result()
            return
        await flight.changed.wait()
