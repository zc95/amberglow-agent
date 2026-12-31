"""单点预报的缓存策略。刷新计划、场次合并和有效期计算不依赖网络或数据库。"""

from dataclasses import dataclass, field
from datetime import datetime, timedelta
from typing import NamedTuple

from app.core.config import settings
from app.domain.astronomy import TZ
from app.domain.forecast import FALLBACK_LIMIT, Event, Snapshot, Surface
from app.domain.places import CITIES
from app.infrastructure import atlas, runs, weather


class Update(NamedTuple):
    cloud: bool
    surface: bool
    air: bool


def air_time(snap: Snapshot | None) -> datetime | None:
    return snap.frames[0].air_at if snap and snap.frames else None


def complete_air(snap: Snapshot) -> bool:
    """首次获取或旧字段到期后，即使没有回退标记也要补查缺测。"""
    return air_time(snap) is not None and all(
        event.aod is not None and event.surface.pm2_5 is not None for event in snap.events
    )


def recent(stamp: datetime | None, now: datetime) -> bool:
    return (
        stamp is not None
        and stamp.astimezone(TZ).date() == now.date()
        and timedelta(0) <= now - stamp < FALLBACK_LIMIT
    )


def needs_update(prev: Snapshot | None, batches: runs.Batches, now: datetime) -> Update:
    if not prev:
        return Update(True, True, True)
    stale = prev.stale_sources
    ttl = settings.forecast_ttl
    # 正常发布批次的复用时长不受两小时故障回退上限约束。
    return Update(
        "cloud" in stale
        or not batches.reusable(prev.cloud_at, now, runs.CLOUD, ttl)
        or not weather.has_upcoming_clouds(prev.events, now),
        "surface" in stale
        or not prev.surface_at
        or not 0 <= (now - prev.surface_at).total_seconds() < ttl,
        "air" in stale
        or not complete_air(prev)
        or not batches.reusable(air_time(prev), now, runs.AIR, 3600),
    )


@dataclass
class Refresh:
    """本轮通过校验的候选值。只有合并时才会接触旧值。"""

    city: str
    due: Update
    fetched_at: datetime
    cloud: Snapshot | None = None
    surface_at: datetime | None = None
    surface: dict = field(default_factory=dict)
    air_at: datetime | None = None
    air: dict[datetime, dict] = field(default_factory=dict)

    def cloud_base(self, prev: Snapshot | None, now: datetime) -> Snapshot | None:
        # 分层、趋势和太阳方向来自同一批云量，不跨批次拼接。
        if self.cloud and weather.has_upcoming_clouds(self.cloud.events, now):
            return self.cloud
        if (
            prev
            and prev.cloud_at
            and (not self.due.cloud or recent(prev.cloud_at, now))
            and weather.has_upcoming_clouds(prev.events, now)
        ):
            return prev
        return None


GROUND_FIELDS = ("visibility_m", "fog", "precipitation_code", "precipitation_probability")
AIR_FIELDS = ("aod", "pm2_5")


def merge_fields(
    event: Event,
    old: Event | None,
    fields: tuple[str, ...],
    values: dict,
    previous_at: datetime | None,
    refresh: bool,
    now: datetime,
) -> bool:
    """按字段合并。返回是否发生回退。显式的零、False 和无降水均优先于旧值。"""
    carried = False
    for name in fields:
        target = event if name == "aod" else event.surface
        if name in values:
            setattr(target, name, values[name])
            continue
        if old is None:
            continue
        value = getattr(old if name == "aod" else old.surface, name)
        stamp = old.carried_at.get(name, previous_at)
        if value is None or stamp is None:
            continue
        if refresh:
            if not recent(stamp, now):
                continue
            event.carried_at[name] = stamp
            carried = True
        setattr(target, name, value)
    return carried


def assemble(prev: Snapshot | None, update: Refresh, now: datetime) -> Snapshot:
    """成功、部分成功和故障共用一次合并。now 为完成取数后的判定时刻。"""
    base = update.cloud_base(prev, now)
    city = update.city
    snap = Snapshot(
        id="",
        city=city,
        grid=base.grid if base else CITIES[city],
        fetched_at=update.fetched_at,
        cloud_at=base.cloud_at if base else None,
        events=[e.model_copy(deep=True) for e in base.events]
        if base
        else weather.events(city, now, None),
    )
    if base and base is prev and update.due.cloud:
        snap.stale_sources.append("cloud")

    previous = {(e.day, e.period): e for e in prev.events} if prev else {}
    ground_at = prev.surface_at if prev else None
    air_at = air_time(prev)
    new_ground = old_ground = old_air = False
    for event in snap.events:
        old = previous.get((event.day, event.period))
        event.surface, event.aod, event.carried_at = Surface(), None, {}
        readings = weather.surface_readings(update.surface, event) if update.surface else {}
        new_ground |= bool(readings)
        old_ground |= merge_fields(
            event, old, GROUND_FIELDS, readings, ground_at, update.due.surface, now
        )
        old_air |= merge_fields(
            event,
            old,
            AIR_FIELDS,
            update.air.get(event.valid_at, {}),
            air_at,
            update.due.air,
            now,
        )

    if new_ground:
        snap.surface_at = update.surface_at
    elif old_ground or not update.due.surface:
        snap.surface_at = ground_at
    if old_ground:
        snap.stale_sources.append("surface")
    if old_air:
        snap.stale_sources.append("air")
    if update.due.air and not old_air:
        air_at = None
    # 即使云量不可用，也将空气读数与原始时刻一起写入内部记录。
    air_at = update.air_at or air_at
    if base or air_at:
        snap.frames = atlas.local_frames(city, snap.events, air_at)
    # 状态变化可能需要新 ID，但绝不能把重试时间作为原始取数时间。
    stamps = [snap.cloud_at, snap.surface_at, air_time(snap)]
    if prev:
        stamps.append(prev.fetched_at)
    snap.fetched_at = max((t for t in stamps if t is not None), default=update.fetched_at)
    return snap


def surface_only(snap: Snapshot) -> Snapshot:
    """无云量时只向页面返回天文和近地预报，内部的空气数据不参与提示和过期计时。"""
    if not snap.frames:
        return snap
    public = snap.model_copy(deep=True)
    public.frames = []
    public.stale_sources = [name for name in snap.stale_sources if name != "air"]
    for event in public.events:
        event.aod = event.surface.pm2_5 = None
        for name in AIR_FIELDS:
            event.carried_at.pop(name, None)
    return public
