"""复用页面加载的区域图，按快照、场次和模式读取周边地点的火烧云指数。"""

import asyncio
from collections import OrderedDict
from dataclasses import dataclass
from math import floor
from time import monotonic
from weakref import WeakValueDictionary

from app.core.config import settings
from app.domain.forecast import Event, Frame, Snapshot, WeatherModel, display_vividness, solar_event
from app.domain.places import CITIES, LABELS
from app.infrastructure import atlas


@dataclass(frozen=True)
class Region:
    frames: list[Frame]
    # 表示是否只执行了预览流程。完整流程也可能因上游限额缺少部分读数。
    preview: bool


# 服务以单进程运行。相同快照的并发请求共享数据，不同快照独立更新。
_regions: OrderedDict[str, tuple[float, Region]] = OrderedDict()
_locks: WeakValueDictionary[str, asyncio.Lock] = WeakValueDictionary()
MAX_REGIONS = 32


async def load_region(client, snap: Snapshot, *, preview: bool = False) -> Region:
    async with _locks.setdefault(snap.id, asyncio.Lock()):
        cached = _regions.get(snap.id)
        if (
            cached
            and monotonic() - cached[0] < settings.forecast_ttl
            and (preview or not cached[1].preview)
        ):
            _regions.move_to_end(snap.id)
            return cached[1]
        frames = await atlas.regional(client, snap.city, snap.events, preview=preview)
        result = Region(frames, preview)
        if frames:
            _regions[snap.id] = (monotonic(), result)
            _regions.move_to_end(snap.id)
            if len(_regions) > MAX_REGIONS:
                _regions.popitem(last=False)
        return result


# 按页面的场次顺序找到对应帧。过期或另一份快照的区域图都不能用。
def region_frame(snap: Snapshot, event: Event, *, allow_preview: bool = False) -> Frame | None:
    cached = _regions.get(snap.id)
    if not cached or monotonic() - cached[0] >= settings.forecast_ttl:
        return None
    if cached[1].preview and not allow_preview:
        return None
    frames = cached[1].frames
    index = snap.events.index(event)
    return frames[index] if index < len(frames) else None


# 与前端 fieldScale.interpolateField 一致。四个格点有效权重不足一半时不推算。
def grid_value(values: list[float | None], size: int, x: float, y: float) -> float | None:
    if size < 2 or len(values) != size * size:
        return None
    col, row = min(floor(x), size - 2), min(floor(y), size - 2)
    dx, dy = x - col, y - row
    total = weight = 0.0
    for j, wy in enumerate((1 - dy, dy)):
        for i, wx in enumerate((1 - dx, dx)):
            value = values[(row + j) * size + col + i]
            if value is not None:
                total += value * wx * wy
                weight += wx * wy
    return total / weight if weight > 0.5 else None


# 复用 regionGrid.read 的格距和参考点权重。先插值原始数值，再转成页面展示指数。
def estimate_glow(frame: Frame, key: str, model: WeatherModel, local: float | None) -> float | None:
    lat, lon = CITIES[key]
    n = frame.size - 1
    x = (0.5 + (lon - frame.center[1]) / 3.5) * n
    y = (0.5 - (lat - frame.center[0]) / 3) * n
    if not (0 <= x <= n and 0 <= y <= n):
        return None
    base = grid_value(frame.glow.get(model, []), frame.size, x, y)
    if base is None:
        return None

    distance = (x - round(x)) ** 2 + (y - round(y)) ** 2
    points = [(frame.location, local)]
    points.extend((p.location, p.glow.get(model)) for p in frame.places.values())
    total = weight = 0.0
    for location, value in points:
        if location is None or value is None:
            continue
        dx = (lon - location[1]) * n / 3.5
        dy = (lat - location[0]) * n / 3
        d2 = dx * dx + dy * dy
        if d2 < 1e-18:
            return value
        if d2 >= 1:
            continue
        aligned = abs(x - dx - round(x - dx)) < 1e-9 and abs(y + dy - round(y + dy)) < 1e-9
        w = (1 if aligned else distance) * (1 - d2) ** 2 / d2
        total += value * w
        weight += w
    return (base + total) / (1 + weight)


# 地名参考点按当地太阳时刻计算，网格估值则按页面中心城市的整点取值。
def place_glow(frame: Frame, key: str, event: Event, model: WeatherModel) -> dict:
    point = frame.places.get(key)
    if point is not None:
        value = point.glow.get(model)
        source = "地点预报"
        valid_at = solar_event(key, event.day, event.period).valid_at
    else:
        value = estimate_glow(frame, key, model, event.for_model(model).vividness_index)
        source = "地图插值估算"
        valid_at = event.valid_at
    return {
        "city": LABELS[key],
        "source": source if value is not None else "暂无数据",
        "valid_at": valid_at.isoformat(timespec="minutes"),
        "glow_index": display_vividness(value) if value is not None else None,
    }
