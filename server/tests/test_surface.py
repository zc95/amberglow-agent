import asyncio
from datetime import date

import httpx

from app.agent.planner import rules
from app.agent.tools.executor import execute
from app.domain.forecast import Hour, Layers, Surface, solar_event
from app.infrastructure import weather


def test_vividness_lower_bound():
    e = solar_event("苏州", date(2026, 12, 25), "morning")
    for index, expected in [
        (0, "显色潜力很低"),
        (0.007, "显色潜力很低"),
        (0.01, "微烧"),
        (0.05, "小烧"),
    ]:
        clouds = Layers(low=0, mid=0, high=index * 100)
        e.trend = [Hour(time=e.valid_at, models={"GFS": clouds, "ECMWF": clouds})] * 5
        assert e.vividness_index == index and e.vividness == expected


def test_surface_hour_units_and_fog():
    e = solar_event("苏州", date(2026, 12, 25), "evening")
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
    assert rules("能见度如何").actions == ["surface"]
    answer = asyncio.run(
        execute(
            {"event": e, "todo": ["surface"], "question": "会有雾吗", "answers": [], "steps": []}
        )
    )["answers"][0]
    assert "0.8 公里" in answer and "有雾" in answer and "17:00–18:00 降水概率为0%" in answer
    data["hourly"]["weather_code"] = [3]
    e.surface = weather.surface_at(data, e)
    assert e.surface.fog is False
    state = {"event": e, "todo": ["surface"], "question": "会有雾吗", "answers": [], "steps": []}
    assert "预计无雾" in asyncio.run(execute(state))["answers"][0]
    data["hourly_units"]["visibility"] = "km"
    data["hourly"]["weather_code"] = [None]
    data["hourly"]["precipitation_probability"] = [0, 102]
    assert weather.surface_at(data, e) == Surface()
    assert weather.surface_at({}, e) == Surface()


def test_pm25_answer_uses_the_selected_forecast():
    e = solar_event("苏州", date(2026, 12, 25), "morning")
    for q in ("PM2.5多少", "pm25", "PM二点五", "细颗粒物"):
        assert rules(q).actions == ["surface"]
    assert rules("PM2.5会挡光吗").actions == ["surface", "direction"]
    state = {"event": e, "todo": ["surface"], "question": "PM2.5多少", "answers": [], "steps": []}
    assert "PM2.5 预报暂无数据" in asyncio.run(execute(state))["answers"][0]
    e.surface.pm2_5 = 0
    e.sunward_pm2_5 = 13.1
    answer = asyncio.run(execute(state))["answers"][0]
    assert "0.0 μg/m³" in answer and "13.1 μg/m³" in answer and "降水" not in answer


def test_surface_failure_preserves_clouds():
    def handle(req):
        if "models" in req.url.params:
            return httpx.Response(200, json={"hourly": {"time": []}})
        return httpx.Response(503)

    async def check():
        async with httpx.AsyncClient(transport=httpx.MockTransport(handle)) as c:
            data = await weather.request(c, 31.3, 120.6)
            assert data["surface"] == {} and "hourly" in data

    asyncio.run(check())


def test_precipitation_uses_end_of_hour_and_keeps_fog_separate():
    e = solar_event("苏州", date(2026, 12, 25), "evening")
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
    state = {"event": e, "todo": ["surface"], "question": "有大雨吗", "answers": [], "steps": []}
    answer = asyncio.run(execute(state))["answers"][0]
    assert "90%" in answer and "小雨" in answer and "大雨" not in answer
    for bad_code in (None, 3, 65.5, 101):
        data["hourly"]["weather_code"][1] = bad_code
        e.surface = weather.surface_at(data, e)
        assert e.surface.precipitation_type is None
        assert "不能用概率推断雨量" in asyncio.run(execute(state))["answers"][0]
