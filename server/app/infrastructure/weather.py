"""按预报场次对齐上游逐小时数据，保留缺测值，避免把未知云量解释为晴天。"""

import math
from datetime import datetime, timedelta

import httpx

from app.domain.astronomy import TZ
from app.domain.forecast import (
    MODELS,
    PRECIPITATION_TYPES,
    Event,
    Hour,
    Layers,
    Surface,
    assess,
    solar_event,
    visible_cover,
)

ENDPOINT = "https://api.open-meteo.com/v1/forecast"
FIELDS = {
    "low": "cloud_cover_low",
    "mid": "cloud_cover_mid",
    "high": "cloud_cover_high",
    "wind": "wind_speed_10m",
}


WEATHER_CODES = {0, 1, 2, 3, 45, 48, *PRECIPITATION_TYPES}
SURFACE_FIELDS = "visibility,precipitation_probability,weather_code"
CLOUD_PARAMS = {
    "hourly": ",".join(FIELDS.values()),
    "models": ",".join(MODELS.values()),
    "wind_speed_unit": "ms",
}


async def surface(client: httpx.AsyncClient, lat: float, lon: float) -> dict:
    """近地组合预报独立于两套云量模式，降水概率来自集合预报。"""
    response = await client.get(
        ENDPOINT,
        params={
            "latitude": lat,
            "longitude": lon,
            "forecast_days": 3,
            "timezone": "Asia/Shanghai",
            "hourly": SURFACE_FIELDS,
        },
        timeout=4,
    )
    response.raise_for_status()
    data = response.json()
    return data if isinstance(data, dict) and data.get("utc_offset_seconds") == 28800 else {}


def reading(data: dict, key: str, units: tuple[str, ...], slot: datetime) -> float | None:
    """按北京时间整点、单位和数值类型筛选单条读数。"""
    try:
        if data["hourly_units"][key] not in units:
            return None
        hourly = data["hourly"]
        times, values = hourly["time"], hourly[key]
        if not isinstance(times, list) or not isinstance(values, list):
            return None
        idx = times.index(slot.astimezone(TZ).strftime("%Y-%m-%dT%H:00"))
        n = values[idx]
        if type(n) in (int, float) and math.isfinite(n) and n >= 0:
            return n
    except (KeyError, TypeError, IndexError, ValueError, OverflowError):
        pass
    return None


def surface_readings(data: dict, event: Event) -> dict:
    """缺测时省略键。有效的无降水代码则显式清除旧降水类型。"""
    values = {}
    visibility = reading(data, "visibility", ("m",), event.valid_at)
    if visibility is not None:
        values["visibility_m"] = visibility
    # 雾取最近整点；降水类型和概率取覆盖日出或日落的小时结束时刻。
    code = reading(data, "weather_code", ("wmo code",), event.valid_at)
    if code in WEATHER_CODES:
        values["fog"] = code in (45, 48)
    rain = reading(data, "weather_code", ("wmo code",), event.precipitation_end)
    if rain in WEATHER_CODES:
        values["precipitation_code"] = int(rain) if rain in PRECIPITATION_TYPES else None
    probability = reading(data, "precipitation_probability", ("%",), event.precipitation_end)
    if probability is not None and probability <= 100:
        values["precipitation_probability"] = round(probability)
    return values


def surface_at(data: dict, event: Event) -> Surface:
    return Surface(**surface_readings(data, event))


# client：应用生命周期内复用的异步 HTTP 客户端。
# lat：采样点纬度，单位为度，北纬为正。
# lon：采样点经度，单位为度，东经为正。
async def clouds(client: httpx.AsyncClient, lat: float, lon: float) -> dict:
    response = await client.get(
        ENDPOINT,
        params={
            "latitude": round(lat, 4),
            "longitude": round(lon, 4),
            **CLOUD_PARAMS,
            "forecast_days": 3,
            "timezone": "Asia/Shanghai",
        },
    )
    response.raise_for_status()
    return response.json()


# data：上游返回的逐时数据，按时间索引读取。
# slot：待匹配的带时区预报整点。
def layers(data: dict, slot: datetime) -> dict[str, Layers]:
    hourly = data["hourly"]
    # 下方用北京时间字符串查找整点，时区不一致会让整组云量错位。
    if data["utc_offset_seconds"] != 28800:
        raise ValueError("意外的预报时区")
    key = slot.astimezone(TZ).strftime("%Y-%m-%dT%H:00")
    if key not in hourly["time"]:
        return {name: Layers() for name in MODELS}
    idx = hourly["time"].index(key)
    result = {}
    for name, model in MODELS.items():
        values = {}
        for field, variable in FIELDS.items():
            channel = f"{variable}_{model}"
            series = hourly.get(channel) or []
            unit = "m/s" if field == "wind" else "%"
            if (
                data["hourly_units"].get(channel) == unit
                and isinstance(series, list)
                and len(series) > idx
            ):
                n = series[idx]
                if (
                    type(n) in (int, float)
                    and n >= 0
                    and (field == "wind" or n <= 100)
                    and math.isfinite(n)
                ):
                    values[field] = n
        result[name] = Layers(**values)
    return result


def has_upcoming_clouds(events: list[Event], now: datetime) -> bool:
    """至少有一个尚未结束的场次能读取完整的分层云量。"""
    return any(
        visible_cover(model) is not None
        for event in events
        if event.end > now
        for model in event.models.values()
    )


# city：地点目录中已校验的城市或区县查询键。
# now：用于判断日期和缓存时效的当前时间。
# data：上游返回的逐时数据，按时间索引读取。
def events(city: str, now: datetime, data: dict | None) -> list[Event]:
    result = []
    # 由同一批逐时数据生成多天场次，切换日期时无需逐场请求上游。
    # 仍取三天逐时资料，明晚西部地区日落后两小时可能跨过午夜。
    for offset in range(2):
        for period in ("morning", "evening"):
            event = solar_event(city, now.astimezone(TZ).date() + timedelta(days=offset), period)
            if data is not None:
                for shift in range(-2, 3):
                    slot = event.valid_at + timedelta(hours=shift)
                    event.trend.append(Hour(time=slot, models=layers(data, slot)))
                event.models = event.trend[2].models
                event.level, event.reason, event.score = assess(event.models)
            result.append(event)
    if data is not None and not has_upcoming_clouds(result, now):
        raise ValueError("无可用时次")
    return result
