import asyncio
import logging
import math
from datetime import datetime, timedelta

import httpx

from app.domain.forecast import (
    CITIES,
    LOW_CLOUD_GAP,
    MODELS,
    PRECIPITATION_TYPES,
    TZ,
    Event,
    Hour,
    Layers,
    Surface,
    assess,
    solar_event,
)
from app.infra import sky_cache

ENDPOINT = "https://api.open-meteo.com/v1/forecast"
FIELDS = {
    "low": "cloud_cover_low",
    "mid": "cloud_cover_mid",
    "high": "cloud_cover_high",
    "wind": "wind_speed_10m",
}


CLOUD_PARAMS = {
    "hourly": ",".join(FIELDS.values()),
    "models": ",".join(MODELS.values()),
    "wind_speed_unit": "ms",
}


async def request(
    client: httpx.AsyncClient, lat: float, lon: float, include_surface: bool = True
) -> dict:
    if not include_surface:
        _, rows = await sky_cache.points(client, ENDPOINT, CLOUD_PARAMS, [(lat, lon)], ttl=900)
        return rows[0]
    data, near_ground = await asyncio.gather(clouds(client, lat, lon), surface(client, lat, lon))
    data["surface"] = near_ground
    return data


async def surface(client: httpx.AsyncClient, lat: float, lon: float) -> dict:
    # 使用默认组合预报，降水概率来自集合预报，不标成某一套确定性模式。
    try:
        response = await client.get(
            ENDPOINT,
            params={
                "latitude": lat,
                "longitude": lon,
                "forecast_days": 3,
                "timezone": "Asia/Shanghai",
                "hourly": "visibility,precipitation_probability,weather_code",
            },
            timeout=4,
        )
        response.raise_for_status()
        data = response.json()
        if isinstance(data, dict) and data.get("utc_offset_seconds") == 28800:
            return data
    except (httpx.HTTPError, ValueError) as exc:
        logging.getLogger(__name__).warning("surface_unavailable error=%s", type(exc).__name__)
    return {}


def surface_at(data: dict, event: Event) -> Surface:
    def value(key: str, unit: str, slot: datetime) -> float | None:
        try:
            if data["hourly_units"][key] != unit:
                return None
            hourly = data["hourly"]
            idx = hourly["time"].index(slot.astimezone(TZ).strftime("%Y-%m-%dT%H:00"))
            n = hourly[key][idx]
            if type(n) in (int, float) and math.isfinite(n) and n >= 0:
                return n
        except (KeyError, TypeError, IndexError, ValueError, AttributeError):
            pass
        return None

    code = value("weather_code", "wmo code", event.valid_at)
    # 雾用最近整点。降水代码描述前一小时，按与降水概率相同的结束整点读取。
    rain_code = value("weather_code", "wmo code", event.precipitation_end)
    probability = value("precipitation_probability", "%", event.precipitation_end)
    return Surface(
        precipitation_code=int(rain_code) if rain_code in PRECIPITATION_TYPES else None,
        visibility_m=value("visibility", "m", event.valid_at),
        fog=code in (45, 48) if code is not None and code <= 99 and code == int(code) else None,
        precipitation_probability=round(probability)
        if probability is not None and probability <= 100
        else None,
    )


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


def layers(data: dict, slot: datetime) -> dict[str, Layers]:
    hourly = data["hourly"]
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
            if data["hourly_units"].get(channel) == unit and len(series) > idx:
                values[field] = series[idx]
        result[name] = Layers(**values)
    return result


def events(city: str, now: datetime, data: dict | None) -> list[Event]:
    result = []
    for offset in range(3):
        for period in ("morning", "evening"):
            event = solar_event(city, now.astimezone(TZ).date() + timedelta(days=offset), period)
            if data is not None:
                for shift in range(-2, 3):
                    slot = event.valid_at + timedelta(hours=shift)
                    event.trend.append(Hour(time=slot, models=layers(data, slot)))
                event.surface = surface_at(data.get("surface", {}), event)
                event.models = event.trend[2].models
                event.level, event.reason, event.score = assess(event.models)
            result.append(event)
    if data is not None and not any(m.low is not None for e in result for m in e.models.values()):
        raise ValueError("无可用时次")
    return result


async def directional(client: httpx.AsyncClient, event: Event) -> str:
    """在太阳方向约 60 km 处取一格，只作遮挡风险提示。"""
    lat, lon = CITIES[event.city]
    theta = math.radians(event.bearing)
    data = await request(
        client,
        lat + 60 / 111 * math.cos(theta),
        lon + 60 / 111 * math.sin(theta) / math.cos(math.radians(lat)),
        False,
    )
    a, b = layers(data, event.valid_at).values()
    if a.low is None or b.low is None:
        return "太阳方向的两套低云资料不全，无法判断远处遮挡。"
    risk = (
        "两套模式有分歧"
        if abs(a.low - b.low) > LOW_CLOUD_GAP
        else ("需留意云带遮挡" if max(a.low, b.low) > 45 else "低云覆盖相对较少")
    )
    return (
        f"太阳{event.bearing}° 方向约 60 公里处，GFS / ECMWF 低云量为 {a.low:g}% / {b.low:g}%。"
        f"{risk}。单个网格无法确认真实光路。"
    )
