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
    obstruction,
    solar_event,
    visible_cover,
    weighted_vividness,
    window_average,
)
from app.domain.places import CITIES, CITY_CENTERS, DISTRICT_PARENTS, LABELS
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
    air_slots: tuple[datetime, ...] = (),
    cloud_slots: tuple[datetime, ...] = (),
):
    params = (
        {"hourly": f"{AOD},{PM25}", "domains": "cams_global"}
        if endpoint == AIR
        else weather.CLOUD_PARAMS
    )
    if surface:
        params = {"hourly": weather.SURFACE_FIELDS}

    def usable_air(row: dict) -> bool:
        return any(
            aerosol(row, slot, variable) is not None for slot in air_slots for variable in AIR_UNITS
        )

    def complete_air(row: dict) -> bool:
        return bool(air_slots) and all(
            aerosol(row, slot, variable) is not None for slot in air_slots for variable in AIR_UNITS
        )

    # 只有目标时刻三层云量齐全的模式才可评分。保留单模式，另一模式稍后补查。
    def cloud_readings(row: dict):
        for slot in cloud_slots:
            for layer in sample(row, slot).values():
                yield visible_cover(layer) is not None

    def usable_cloud(row: dict) -> bool:
        return any(cloud_readings(row))

    def complete_cloud(row: dict) -> bool:
        return all(cloud_readings(row))

    is_cloud = endpoint == weather.ENDPOINT and not surface
    usable = complete = None
    if is_cloud:
        cloud_slots = cloud_slots or (datetime.now(TZ),)
        usable, complete = usable_cloud, complete_cloud
    elif endpoint == AIR:
        usable, complete = usable_air, complete_air

    try:
        return await sky_cache.points(
            client,
            endpoint,
            params,
            locations,
            ttl=settings.forecast_ttl if surface else 3600,
            usable=usable,
            complete=complete,
            partial_ttl=60 if is_cloud else 0,
            local_first=endpoint == AIR and len(locations) != SIZE**2,
        )
    except (httpx.HTTPError, ValueError) as exc:
        logger.warning(
            "atlas_unavailable endpoint=%s points=%d error=%s status=%s",
            endpoint,
            len(locations),
            type(exc).__name__,
            exc.response.status_code if isinstance(exc, httpx.HTTPStatusError) else "-",
        )
        return datetime.now(TZ), []


# row：单一坐标的逐时响应。
# slot：待匹配的带时区预报整点。
# variable：空气质量字段名，默认读取 AOD，也可指定 PM2.5。
def aerosol(row: dict, slot: datetime, variable: str = AOD) -> float | None:
    if row.get("utc_offset_seconds") != 28800:
        return None
    return weather.reading(row, variable, AIR_UNITS[variable], slot)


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
    """只请求城市参考点的空气质量，逐场匹配整点。"""
    air_at, rows = await batch(
        client, [CITIES[city]], AIR, air_slots=tuple(e.valid_at for e in events)
    )
    row = rows[0] if rows else {}
    for event in events:
        event.aod = aerosol(row, event.valid_at)
        event.surface.pm2_5 = aerosol(row, event.valid_at, PM25)
    if not any(e.aod is not None or e.surface.pm2_5 is not None for e in events):
        air_at = None
    return local_frames(city, events, air_at)


def local_frames(city: str, events: list[Event], air_at: datetime | None) -> list[Frame]:
    center = grid(city)[CENTER]
    return [
        Frame(size=SIZE, center=center, location=CITIES[city], cloud_at=None, air_at=air_at)
        for _ in events
    ]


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


# 按统一的五整点序列取数。云量接口已经返回整天的逐时值，不增加请求或采样点。
def hourly_layers(row: dict, event: Event) -> list[dict[str, Layers]]:
    return [sample(row, event.valid_at + timedelta(hours=h)) for h in range(-2, 3)]


# 以相同拍摄窗口评估太阳方向的遮挡、高云空隙和可见云带。
def path_risk(
    origin: sky_cache.Point, event: Event, rows: dict[sky_cache.Point, dict]
) -> tuple[
    dict[str, tuple[float | None, float | None]],
    dict[str, float | None],
    dict[str, float | None],
]:
    near, far = (hourly_layers(rows.get(p, {}), event) for p in path_points(origin, event.bearing))
    window = event.window_hours
    risks, gaps, covers = {}, {}, {}
    for name in MODELS:
        risks[name] = (
            window_average([obstruction(hour[name]) for hour in near], window),
            window_average([obstruction(hour[name]) for hour in far], window),
        )
        # 高云空隙是区域覆盖率的近似，不等于太阳方向一定有透光缝。
        a = window_average([hour[name].high for hour in near], window)
        b = window_average([hour[name].high for hour in far], window)
        gaps[name] = None if a is None or b is None else 1 - (a + b) / 200
        covers[name] = window_average([visible_cover(hour[name]) for hour in near], window)
    return risks, gaps, covers


# 城市快照存储方向分析，后续仅刷新空气数据时沿用同一批云量。
def sampling_hours(events):
    return tuple(sorted({e.valid_at + timedelta(hours=h) for e in events for h in range(-2, 3)}))


async def sunward(client: httpx.AsyncClient, city: str, events: list[Event]) -> None:
    """云量刷新时一次获取城市四场的方向格点，首页无需等待整张霞图。"""
    origin = CITIES[city]
    points = list(dict.fromkeys(p for e in events for p in path_points(origin, e.bearing)))
    _, rows = await batch(client, points, weather.ENDPOINT, cloud_slots=sampling_hours(events))
    lookup = dict(zip(points, rows, strict=False))
    for event in events:
        event.sunward, event.upper_gap, event.horizon_cover = path_risk(origin, event, lookup)


# 每个地点需云量、空气质量和近地天气三组数据，限制冷启动用量。
PLACE_LIMIT = 40
COMPARISON_LIMIT = 5


def _grid_distances(city: str) -> dict[str, float]:
    """用格网中心判定覆盖范围，用用户选中的实际坐标计算球面距离（公里）。"""
    lat, lon = CITIES[city]
    north, east = grid(city)[CENTER]
    distances = {}
    cos_lat = math.cos(math.radians(lat))
    for key, (y, x) in CITIES.items():
        if (y, x) == (lat, lon) or abs(y - north) > 1.5 or abs(x - east) > 1.75:
            continue
        dy = math.sin(math.radians(y - lat) / 2)
        dx = math.sin(math.radians(x - lon) / 2)
        a = dy * dy + cos_lat * math.cos(math.radians(y)) * dx * dx
        distances[key] = 2 * 6371 * math.asin(math.sqrt(a))
    return distances


def _closest(distances: dict[str, float]) -> list[str]:
    candidates = [(km, key) for key, km in distances.items() if km <= settings.nearby_radius_km]
    return [key for _, key in sorted(candidates)[:COMPARISON_LIMIT]]


def comparison_places(city: str, *, scope: str = "places") -> list[str]:
    """先筛范围再取最近的地点，不用本市或其他层级凑足城市数量。"""
    distances = _grid_distances(city)
    if scope == "cities":
        home = DISTRICT_PARENTS.get(city, city)
        distances = {k: km for k, km in distances.items() if k in CITY_CENTERS and k != home}
    elif scope == "districts":
        distances = {k: km for k, km in distances.items() if k in DISTRICT_PARENTS}
    return _closest(distances)


def nearby_places(city: str) -> list[str]:
    """地图优先补采助手候选，剩余名额沿用全图的行政层级和距离排序。"""
    distances = _grid_distances(city)
    closest = _closest(distances)
    candidates = []
    for key, distance in distances.items():
        if key in closest:
            continue
        name = LABELS[key]
        rank = 0 if "·" not in name else 2 if name.endswith("区") else 1
        candidates.append((rank, distance, key))
    return (closest + [key for _, _, key in sorted(candidates)])[:PLACE_LIMIT]


def point_forecast(point, event, lookup, air, ground):
    """规则格点和地名参考点共用逐时云量、方向遮挡和近地条件计算。"""
    row = lookup[point]
    window = hourly_layers(row, event)
    path, gaps, covers = path_risk(point, event, lookup)
    aod = aerosol(air, event.valid_at)
    surface = weather.surface_at(ground, event)
    return {
        name: weighted_vividness(
            [hour[name] for hour in window],
            window=event.window_hours,
            path=path[name],
            upper_gap=gaps[name],
            horizon_cover=covers[name],
            aod=aod,
            surface=surface,
        )
        for name in MODELS
    }


# 首屏优先取基础云量，辅助数据仅使用已有缓存。完整请求再按额度补采。
async def regional(
    client: httpx.AsyncClient,
    city: str,
    events: list[Event],
    *,
    preview: bool = False,
) -> list[Frame]:
    """按需生成四场霞图。地名参考点使用各自的太阳方位和时刻。"""
    cells = grid(city)
    # 先保证基础云层可用，再消耗区域辅助数据额度。边界外也查方向格，避免边缘虚高。
    slots = sampling_hours(events)
    fetched, rows = await batch(client, cells, weather.ENDPOINT, cloud_slots=slots)
    if not rows:
        return []
    lookup = dict(zip(cells, rows, strict=True))
    coords, scenes, chunks = await asyncio.to_thread(regional_plan, city, events, cells)
    # 先补齐网格的辅助数据，保留下一座城市加载基础云量的额度。
    local_slots = sampling_hours(e for group in scenes for e in group)
    path_slots = tuple(sorted(set(slots) | set(local_slots)))
    with sky_cache.map_details(cache_only=preview):
        (air_at, air), (_, ground), *results = await asyncio.gather(
            batch(client, cells, AIR, air_slots=tuple(e.valid_at for e in events)),
            batch(client, cells, weather.ENDPOINT, surface=True),
            *(batch(client, chunk, weather.ENDPOINT, cloud_slots=path_slots) for chunk in chunks),
        )
    for chunk, (stamp, readings) in zip(chunks, results, strict=True):
        # 边界外的太阳方向格也参与评分，空批次不参与时间计算。
        if any(readings):
            fetched = min(fetched, stamp)
            lookup.update(zip(chunk, readings, strict=True))

    anchors = []
    if coords:
        # 用剩余额度按距离和行政层级补采地名，已缓存的地点仍可复用。
        with sky_cache.map_details(groups=3, cache_only=preview):
            (stamp, clouds), (_, city_air), (_, city_ground) = await asyncio.gather(
                batch(client, coords, weather.ENDPOINT, cloud_slots=local_slots),
                batch(
                    client,
                    coords,
                    AIR,
                    air_slots=tuple({s.valid_at for group in scenes for s in group}),
                ),
                batch(client, coords, weather.ENDPOINT, surface=True),
            )
        if clouds and city_air and city_ground:
            fetched = min(fetched, stamp)
            anchors = list(zip(coords, clouds, city_air, city_ground, strict=True))
            lookup.update((p, row) for p, row, _, _ in anchors if row)

    return await asyncio.to_thread(
        regional_frames, city, events, scenes, cells, lookup, anchors, fetched, air_at, air, ground
    )


def regional_plan(city, events, cells):
    """太阳时刻和方向格是纯计算，避免占用 HTTP 事件循环。"""
    places = nearby_places(city)
    coords = [CITIES[key] for key in places]
    scenes = [[solar_event(key, e.day, e.period) for key in places] for e in events]
    directions = {p for e in events for cell in cells for p in path_points(cell, e.bearing)}
    directions.update(
        p for group in scenes for e in group for p in path_points(CITIES[e.city], e.bearing)
    )
    extra = sorted(directions - set(cells))
    chunks = [extra[i : i + SIZE**2] for i in range(0, len(extra), SIZE**2)]
    return coords, scenes, chunks


def regional_frames(city, events, scenes, cells, lookup, anchors, fetched, air_at, air, ground):
    """只读取已收齐的批次。网络请求和共享缓存留在事件循环。"""
    frames = []
    for event, group in zip(events, scenes, strict=True):
        glow = {name: [] for name in MODELS}
        for i, cell in enumerate(cells):
            values = point_forecast(
                cell, event, lookup, air[i] if air else {}, ground[i] if ground else {}
            )
            for name, value in values.items():
                glow[name].append(value)
        points = {}
        for local, (point, cloud, atmosphere, surface) in zip(group, anchors, strict=False):
            # 仅在该地点三组数据都已取得时显示独立读数，缺测不按零值处理。
            if not (cloud and atmosphere and surface):
                continue
            values = point_forecast(point, local, lookup, atmosphere, surface)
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
                glow=glow,
            )
        )
    return frames
