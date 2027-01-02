import asyncio
from datetime import date

import httpx

from app.domain.forecast import Hour, Layers, Surface, solar_event, vividness_label
from app.infrastructure import weather
from app.services.forecast import fetch_weather
from app.services.forecast_cache import Update


def test_vividness_bands():
    e = solar_event("320500", date(2026, 12, 25), "morning")
    for index, expected in [
        (0, "很低"),
        (0.001, "微微烧"),
        (0.05, "小烧"),
        (0.2, "小烧到中等烧"),
        (0.4, "中等烧"),
        (0.6, "中等烧到大烧"),
        (0.8, "大烧"),
        (1, "典型大烧"),
        (1.5, "优质大烧"),
        (2, "世纪大烧"),
    ]:
        assert vividness_label(index) == expected
        short = {0.2: "小到中烧", 0.6: "中到大烧"}.get(index, expected)
        assert vividness_label(index, short=True) == short
        if index > 1:
            continue
        clouds = Layers(low=0, mid=0, high=index * 100)
        e.trend = [Hour(time=e.valid_at, models={"GFS": clouds, "ECMWF": clouds})] * 5
        assert e.vividness_index == index and e.vividness == expected
        assert e.outlooks["GFS"].vividness_short == short
    assert vividness_label(None, short=True) is None


def test_surface_hour_units_and_fog():
    e = solar_event("320500", date(2026, 12, 25), "evening")
    assert e.solar.hour == 17 and e.valid_at.hour == 17 and e.precipitation_end.hour == 18
    data = {
        "hourly_units": {
            "visibility": "m",
            "weather_code": "wmo code",
            "precipitation_probability": "%",
        },
        "hourly": {
            "time": ["2026-12-25T17:00", "2026-12-25T18:00"],
            "visibility": [800, 2000],
            "weather_code": [45, 3],
            "precipitation_probability": [86, 0],
        },
    }
    e.surface = weather.surface_at(data, e)
    assert e.surface == Surface(fog=True, visibility_m=800, precipitation_probability=0)
    data["hourly"]["weather_code"] = [3]
    e.surface = weather.surface_at(data, e)
    assert e.surface.fog is False
    data["hourly_units"]["visibility"] = "km"
    data["hourly"]["weather_code"] = [None]
    data["hourly"]["precipitation_probability"] = [0, 102]
    assert weather.surface_at(data, e) == Surface()
    assert weather.surface_at({}, e) == Surface()


def test_surface_failure_preserves_clouds():
    def handle(req):
        if "models" in req.url.params:
            return httpx.Response(200, json={"hourly": {"time": []}})
        return httpx.Response(503)

    async def check():
        async with httpx.AsyncClient(transport=httpx.MockTransport(handle)) as c:
            (_, data), (stamp, surface) = await fetch_weather(
                c, "320500", Update(True, True, False)
            )
            assert stamp is None and surface == {} and "hourly" in data

    asyncio.run(check())


def test_precipitation_uses_end_of_hour_and_keeps_fog_separate():
    e = solar_event("320500", date(2026, 12, 25), "evening")
    data = {
        "hourly_units": {"weather_code": "wmo code", "precipitation_probability": "%"},
        "hourly": {
            "time": ["2026-12-25T17:00", "2026-12-25T18:00"],
            "weather_code": [45, 61],
            "precipitation_probability": [0, 90],
        },
    }
    e.surface = weather.surface_at(data, e)
    assert e.surface.fog is True
    assert e.surface.precipitation_type == "小雨"
    assert e.surface.precipitation_probability == 90
    for bad_code in (None, 3, 65.5, 101):
        data["hourly"]["weather_code"][1] = bad_code
        e.surface = weather.surface_at(data, e)
        assert e.surface.precipitation_type is None
