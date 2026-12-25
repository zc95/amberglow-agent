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
    PlaceGlow,
    assess,
    obstruction,
    solar_event,
    weighted_vividness,
)
from app.domain.places import CITIES, LABELS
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


# 每个地点需云量、空气质量和近地天气三组数据，限制冷启动用量。
PLACE_LIMIT = 40


def nearby_places(city: str) -> list[str]:
    """优先取图内地级市，再按距原点的距离补充县市和城区。"""
    lat, lon = CITIES[city]
    north, east = grid(city)[CENTER]
    candidates = []
    for key, (y, x) in CITIES.items():
        if (y, x) == (lat, lon) or abs(y - north) > 1.5 or abs(x - east) > 1.75:
            continue
        name = LABELS[key]
        rank = 0 if "·" not in name else 2 if name.endswith("区") else 1
        distance = math.hypot(y - lat, (x - lon) * math.cos(math.radians(lat)))
        candidates.append((rank, distance, key))
    return [key for _, _, key in sorted(candidates)[:PLACE_LIMIT]]


def point_forecast(point, event, lookup, air, ground):
    """规则格点和地名参考点共用逐时云量、方向遮挡和近地条件计算。"""
    row = lookup[point]
    window = [sample(row, event.valid_at + timedelta(hours=h)) for h in (-1, 0, 1)]
    path = path_risk(point, event, lookup)
    aod = aerosol(air, event.valid_at)
    surface = weather.surface_at(ground, event)
    values = {
        name: weighted_vividness(
            [hour[name] for hour in window], path=path[name], aod=aod, surface=surface
        )
        for name in MODELS
    }
    return window[1], values


async def regional(client: httpx.AsyncClient, city: str, events: list[Event]) -> list[Frame]:
    """按需生成六场霞图。地名参考点使用各自的太阳方位和时刻。"""
    cells = grid(city)
    # 先保证基础云层可用，再消耗区域辅助数据额度。边界外也查方向格，避免边缘虚高。
    fetched, rows = await batch(client, cells, weather.ENDPOINT)
    if not rows:
        return []
    lookup = dict(zip(cells, rows, strict=True))
    places = nearby_places(city)
    coords = [CITIES[key] for key in places]
    scenes = [[solar_event(key, e.day, e.period) for key in places] for e in events]
    directions = {p for e in events for cell in cells for p in path_points(cell, e.bearing)}
    directions.update(
        p for group in scenes for e in group for p in path_points(CITIES[e.city], e.bearing)
    )
    extra = sorted(directions - lookup.keys())
    chunks = [extra[i : i + SIZE**2] for i in range(0, len(extra), SIZE**2)]
    # 先提交基础图层请求。地名补采分批独立，失败时仍能显示原网格。
    tasks = [batch(client, chunk, weather.ENDPOINT) for chunk in chunks]
    if places:
        tasks.extend(
            [
                batch(client, coords, weather.ENDPOINT),
                batch(client, coords, AIR),
                batch(client, coords, weather.ENDPOINT, surface=True),
            ]
        )
    (air_at, air), (_, ground), *results = await asyncio.gather(
        batch(client, cells, AIR),
        batch(client, cells, weather.ENDPOINT, surface=True),
        *tasks,
    )
    for chunk, (_, readings) in zip(chunks, results[: len(chunks)], strict=True):
        lookup.update(zip(chunk, readings, strict=False))

    anchors = []
    if places:
        (stamp, clouds), (_, city_air), (_, city_ground) = results[-3:]
        if clouds and city_air and city_ground:
            fetched = min(fetched, stamp)
            lookup.update(zip(coords, clouds, strict=True))
            anchors = list(zip(coords, city_air, city_ground, strict=True))

    frames = []
    for event, group in zip(events, scenes, strict=True):
        models = []
        glow = {name: [] for name in MODELS}
        for i, cell in enumerate(cells):
            layers, values = point_forecast(
                cell, event, lookup, air[i] if air else {}, ground[i] if ground else {}
            )
            models.append(layers)
            for name, value in values.items():
                glow[name].append(value)
        points = {}
        for local, (point, atmosphere, surface) in zip(group, anchors, strict=False):
            _, values = point_forecast(point, local, lookup, atmosphere, surface)
            points[local.city] = PlaceGlow(
                location=point,
                glow={k: round(v, 3) if v is not None else None for k, v in values.items()},
            )
        frames.append(
            Frame(
                size=SIZE,
                center=cells[CENTER],
                location=CITIES[city],
                cloud_at=fetched,
                places=points,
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
