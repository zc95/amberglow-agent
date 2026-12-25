"""每城 7 × 7 个采样点，按从北到南、从西到东排列。"""

import asyncio
import logging
import math
from datetime import datetime, timedelta

import httpx

from app.core.config import settings
from app.domain.astronomy import TZ
from app.domain.forecast import (
    MODELS,
    Event,
    Frame,
    Layers,
    assess,
    obstruction,
    weighted_vividness,
)
from app.domain.places import CITIES
from app.infrastructure import sky_cache, weather

SIZE = 7
CENTER = SIZE * SIZE // 2
AIR = "https://air-quality-api.open-meteo.com/v1/air-quality"
AOD = "aerosol_optical_depth"
PM25 = "pm2_5"
AIR_UNITS = {AOD: ("", "1"), PM25: ("μg/m³", "µg/m³")}
logger = logging.getLogger(__name__)


# city：地点目录中已校验的城市或区县查询键。
def grid(city: str):
    # 使用统一格点编号，相邻区县共用重叠的经纬度。标注地点仍以精确参考点为准。
    lat, lon = CITIES[city]
    x0, y0 = round(lon * 12 / 7), round(lat * 2)
    return [((y0 + 3 - y) / 2, (x0 - 3 + x) * 7 / 12) for y in range(SIZE) for x in range(SIZE)]


# client：应用生命周期内复用的异步 HTTP 客户端。
# locations：按返回顺序排列的纬度和经度对列表。
# endpoint：上游服务地址，用于区分天气和空气质量请求。
async def batch(
    client: httpx.AsyncClient,
    locations: list[sky_cache.Point],
    endpoint: str,
    *,
    surface: bool = False,
):
    params = (
        {"hourly": f"{AOD},{PM25}", "domains": "cams_global"}
        if endpoint == AIR
        else weather.CLOUD_PARAMS
    )
    if surface:
        params = {"hourly": weather.SURFACE_FIELDS}
    try:
        return await sky_cache.points(
            client,
            endpoint,
            params,
            locations,
            ttl=settings.forecast_ttl if surface else 3600,
            local_first=endpoint == AIR and len(locations) != SIZE**2,
        )
    except (httpx.HTTPError, ValueError) as exc:
        logger.warning("atlas_unavailable endpoint=%s error=%s", endpoint, type(exc).__name__)
        return datetime.now(TZ), []


# row：单一坐标的逐时响应。
# slot：待匹配的带时区预报整点。
# variable：空气质量字段名，默认读取 AOD，也可指定 PM2.5。
def aerosol(row: dict, slot: datetime, variable: str = AOD) -> float | None:
    try:
        if (
            row["utc_offset_seconds"] != 28800
            or row["hourly_units"][variable] not in AIR_UNITS[variable]
        ):
            return None
        i = row["hourly"]["time"].index(slot.astimezone(TZ).strftime("%Y-%m-%dT%H:00"))
        value = row["hourly"][variable][i]
        if (
            not isinstance(value, bool)
            and isinstance(value, (int, float))
            and math.isfinite(value)
            and value >= 0
        ):
            return value
    except (KeyError, IndexError, TypeError, ValueError, AttributeError):
        pass
    return None


# bearing：相对正北顺时针计量的太阳方位角，单位为度。
def sunward_cell(bearing: int) -> int:
    """约 55 km 的近方形采样网格，取最接近太阳方位的相邻格。"""
    # 网格按行展开，从正北开始顺时针枚举八邻域。上下移动一行对应一个 SIZE。
    offsets = (-SIZE, -SIZE + 1, 1, SIZE + 1, SIZE, SIZE - 1, -1, -SIZE - 1)
    return CENTER + offsets[round(bearing / 45) % 8]


# row：单一坐标的逐时响应。
# slot：待匹配的带时区预报整点。
def sample(row: dict, slot: datetime) -> dict[str, Layers]:
    try:
        return weather.layers(row, slot)
    except (KeyError, ValueError, TypeError, AttributeError, IndexError):
        return {name: Layers() for name in MODELS}


# client：应用生命周期内复用的异步 HTTP 客户端。
# city：地点目录中已校验的城市或区县查询键。
# events：当前快照内按日期和早晚排列的场次。
async def build(client: httpx.AsyncClient, city: str, events: list[Event]) -> list[Frame]:
    """首页只查本地及六场日出日落方向去重后的相邻格，获取太阳方向的 PM2.5 参考值。"""
    cells = grid(city)
    locations = list(
        dict.fromkeys([CITIES[city], *[cells[sunward_cell(e.bearing)] for e in events]])
    )
    air_at, rows = await batch(client, locations, AIR)
    # 多个场次可能共用同一方向的采样点，按坐标索引后可分别读取对应整点。
    by_point = dict(zip(locations, rows, strict=False))
    frames = []
    for event in events:
        row = by_point.get(CITIES[city], {})
        event.aod = aerosol(row, event.valid_at)
        event.surface.pm2_5 = aerosol(row, event.valid_at, PM25)
        adjacent = by_point.get(cells[sunward_cell(event.bearing)], {})
        event.sunward_pm2_5 = aerosol(adjacent, event.valid_at, PM25)
        frames.append(
            Frame(
                size=SIZE,
                center=cells[CENTER],
                location=CITIES[city],
                cloud_at=None,
                air_at=air_at if rows else None,
                fire=[],
                clouds={},
            )
        )
    return frames


def path_points(origin: sky_cache.Point, bearing: int) -> tuple[sky_cache.Point, sky_cache.Point]:
    """从起点经纬度沿太阳方位（真北顺时针度数）投影，再吸附到可复用的区域网格。"""
    lat, lon = origin
    angle = math.radians(bearing)

    def point(km: float) -> sky_cache.Point:
        # 短距离局部近似，东西方向需按纬度缩放。邻近日期常落入同一格。
        north = lat + km * math.cos(angle) / 111.2
        east = lon + km * math.sin(angle) / (111.2 * math.cos(math.radians(lat)))
        return round(north * 2) / 2, round(east * 12 / 7) * 7 / 12

    return point(60), point(150)


def path_risk(
    origin: sky_cache.Point, event: Event, rows: dict[sky_cache.Point, dict]
) -> dict[str, tuple[float | None, float | None]]:
    """用场次的参考时刻和方位，从坐标索引里分别读取两个模式的遮挡风险。"""
    near, far = (
        sample(rows.get(p, {}), event.valid_at) for p in path_points(origin, event.bearing)
    )
    return {name: (obstruction(near[name]), obstruction(far[name])) for name in MODELS}


async def sunward(client: httpx.AsyncClient, city: str, events: list[Event]) -> None:
    """云量刷新时一次获取城市六场的方向格点，首页无需等待整张霞图。"""
    origin = CITIES[city]
    points = list(dict.fromkeys(p for e in events for p in path_points(origin, e.bearing)))
    _, rows = await batch(client, points, weather.ENDPOINT)
    lookup = dict(zip(points, rows, strict=False))
    for event in events:
        event.sunward = path_risk(origin, event, lookup)


async def regional(client: httpx.AsyncClient, city: str, events: list[Event]) -> list[Frame]:
    """按需生成六场霞图。所有格点沿用所选城市场次的方位和时刻，分别计算当地条件。"""
    cells = grid(city)
    # 先保证基础云层可用，再消耗区域辅助数据额度。边界外也查方向格，避免边缘虚高。
    fetched, rows = await batch(client, cells, weather.ENDPOINT)
    if not rows:
        return []
    lookup = dict(zip(cells, rows, strict=True))
    extra = sorted(
        {p for e in events for cell in cells for p in path_points(cell, e.bearing)} - lookup.keys()
    )
    chunks = [extra[i : i + SIZE**2] for i in range(0, len(extra), SIZE**2)]
    (air_at, air), (_, ground), *outer = await asyncio.gather(
        batch(client, cells, AIR),
        batch(client, cells, weather.ENDPOINT, surface=True),
        *(batch(client, chunk, weather.ENDPOINT) for chunk in chunks),
    )
    for chunk, (_, readings) in zip(chunks, outer, strict=True):
        lookup.update(zip(chunk, readings, strict=False))

    frames = []
    for event in events:
        models = []
        glow = {name: [] for name in MODELS}
        for i, cell in enumerate(cells):
            window = [sample(rows[i], event.valid_at + timedelta(hours=h)) for h in (-1, 0, 1)]
            models.append(window[1])
            path = path_risk(cell, event, lookup)
            aod = aerosol(air[i], event.valid_at) if air else None
            surface = weather.surface_at(ground[i] if ground else {}, event)
            for name in MODELS:
                value = weighted_vividness(
                    [hour[name] for hour in window], path=path[name], aod=aod, surface=surface
                )
                glow[name].append(value)
        frames.append(
            Frame(
                size=SIZE,
                center=cells[CENTER],
                location=CITIES[city],
                cloud_at=fetched,
                air_at=air_at if air else None,
                fire=[assess(m)[2] for m in models],
                glow=glow,
                clouds={
                    name: {
                        layer: [getattr(m[name], layer) for m in models]
                        for layer in ("low", "mid", "high")
                    }
                    for name in MODELS
                },
            )
        )
    return frames
