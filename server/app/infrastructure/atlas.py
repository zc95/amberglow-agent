"""每城 7 × 7 个采样点，按从北到南、从西到东排列。"""

import logging
import math
from datetime import datetime, timedelta

import httpx

from app.domain.astronomy import TZ
from app.domain.forecast import MODELS, Event, Frame, Layers, assess, weighted_vividness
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
async def batch(client: httpx.AsyncClient, locations: list[sky_cache.Point], endpoint: str):
    params = (
        {"hourly": f"{AOD},{PM25}", "domains": "cams_global"}
        if endpoint == AIR
        else weather.CLOUD_PARAMS
    )
    try:
        return await sky_cache.points(
            client,
            endpoint,
            params,
            locations,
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
    """首页只查本地及六场日出日落方向去重后的相邻格，保留助手的 PM2.5 依据。"""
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
                aod=[],
                fire=[],
                clouds={},
            )
        )
    return frames


# client：应用生命周期内复用的异步 HTTP 客户端。
# city：地点目录中已校验的城市或区县查询键。
# events：当前快照内按日期和早晚排列的场次。
# kind：cloud 表示云量及鲜艳度，aod 表示气溶胶。
async def regional(
    client: httpx.AsyncClient, city: str, events: list[Event], kind: str
) -> list[Frame]:
    """按需生成一类图层，一次返回三天六场，切换场次不用再次请求。"""
    cells = grid(city)
    air = kind == "aod"
    fetched, rows = await batch(client, cells, AIR if air else weather.ENDPOINT)
    if not rows:
        return []
    frames = []
    for event in events:
        # 云量网格为每个点提取三个时次，空气质量走独立来源，无需计算云层窗口。
        windows = (
            []
            if air
            else [
                [sample(row, event.valid_at + timedelta(hours=h)) for h in (-1, 0, 1)]
                for row in rows
            ]
        )
        # 地图云层展示中间整点，鲜艳度则使用完整窗口，与城市卡片的时间权重一致。
        models = [window[1] for window in windows]
        frames.append(
            Frame(
                size=SIZE,
                center=cells[CENTER],
                location=CITIES[city],
                cloud_at=None if air else fetched,
                air_at=fetched if air else None,
                aod=[aerosol(row, event.valid_at) for row in rows] if air else [],
                fire=[assess(m)[2] for m in models],
                glow={}
                if air
                else {
                    name: [
                        weighted_vividness([hour[name] for hour in window]) for window in windows
                    ]
                    for name in MODELS
                },
                clouds={}
                if air
                else {
                    name: {
                        layer: [getattr(m[name], layer) for m in models]
                        for layer in ("low", "mid", "high")
                    }
                    for name in MODELS
                },
            )
        )
    return frames
