import asyncio
import json
import math
from datetime import datetime

from fastapi.testclient import TestClient

from app.domain.astronomy import TZ
from app.domain.forecast import window_average
from app.infrastructure import atlas, weather
from app.main import app
from tests.test_api import sample, sample_batch, setup


def test_fields_follow_valid_hour_and_missing_points(monkeypatch):
    async def load():
        data = await sample()
        events = weather.events("苏州", datetime.now(TZ), data)
        event = events[2]
        assert event.trend[2].time == event.valid_at
        assert [h.time.hour for h in event.trend] == list(
            range(event.valid_at.hour - 2, event.valid_at.hour + 3)
        )
        monkeypatch.setattr(atlas, "batch", sample_batch)
        frames = await atlas.build(None, event.city, events)
        assert not frames[2].glow
        await atlas.sunward(None, event.city, events)
        original = event.vividness_by_model
        maps = await atlas.regional(None, event.city, events)
        for name, value in original.items():
            assert maps[2].glow[name] == [value] * atlas.SIZE**2
        assert maps[2].location == atlas.CITIES[event.city]
        event.models["GFS"].low = 98
        assert event.aod == 0.16
        assert event.surface.pm2_5 == 12.3
        # 参考拍摄窗口随季节变化，低云只影响中心整点。两侧遮挡均为 0.325。
        normal, blocked = 0.65 * 0.87, 0.65 * 0.02
        average = window_average([normal, normal, blocked, normal, normal], event.window_hours)
        assert event.for_model("GFS").vividness_index == round(average * (1 - 0.75 * 0.325), 3)
        assert event.vividness_index == round(original["ECMWF"], 3)
        assert event.outlooks["ECMWF"].shooting.label != event.outlooks["GFS"].shooting.label
        for hour in event.trend:
            hour.models["GFS"].low = 98
        assert event.vividness_index == round(original["ECMWF"], 3)
        assert event.for_model("GFS").vividness_index == 0.010
        event.trend[2].models["ECMWF"].high = None
        assert event.vividness_index is None
        assert event.outlooks["GFS"].vividness_index == 0.010
        for index in (1, 2, 3):
            event.trend[index].models["ECMWF"].high = 0
        _, rows = await sample_batch(None, None, None)
        row = rows[0]
        row["hourly"][atlas.AOD][event.valid_at.hour + 24] = 0
        assert atlas.aerosol(row, event.valid_at) == 0
        row["hourly_units"][atlas.AOD] = "%"
        assert atlas.aerosol(row, event.valid_at) is None
        assert atlas.aerosol({}, event.valid_at) is None

        async def no_air(client, city, endpoint, *, air_slots=(), cloud_slots=()):
            if endpoint == atlas.AIR:
                return datetime.now(TZ), []
            return await sample_batch(client, city, endpoint)

        monkeypatch.setattr(atlas, "batch", no_air)
        frame = (await atlas.build(None, event.city, events))[2]
        assert frame.cloud_at is None and frame.air_at is None
        assert event.aod is None and event.vividness
        assert event.surface.pm2_5 is None

    asyncio.run(load())


def test_air_components_are_independent():
    instant = datetime(2026, 12, 25, 17, tzinfo=TZ)
    row = {
        "utc_offset_seconds": 28800,
        "hourly_units": {atlas.PM25: "µg/m³", atlas.AOD: ""},
        "hourly": {"time": ["2026-12-25T16:00", "2026-12-25T17:00"], atlas.AOD: [0.1, 0.3]},
    }
    assert atlas.aerosol(row, instant, atlas.PM25) is None
    for value in (None, True, -1, float("nan"), float("inf"), "6"):
        row["hourly"][atlas.PM25] = [12, value]
        assert atlas.aerosol(row, instant, atlas.PM25) is None
    row["hourly"][atlas.PM25] = [12, 0]
    assert atlas.aerosol(row, instant, atlas.PM25) == 0
    row["hourly_units"][atlas.PM25] = "mg/m³"
    assert atlas.aerosol(row, instant, atlas.PM25) is None
    assert atlas.aerosol(row, instant) == 0.3


def test_stages_then_cache(monkeypatch):
    asyncio.run(setup())
    monkeypatch.setattr(weather, "clouds", sample)
    monkeypatch.setattr(weather, "surface", sample)
    monkeypatch.setattr(atlas, "batch", sample_batch)

    async def empty(city):
        return None

    with TestClient(app) as client:

        def stream():
            resp = client.get("/api/forecast/上海")
            assert resp.headers["content-type"].startswith("text/event-stream")
            return [
                json.loads(line[6:]) for line in resp.text.splitlines() if line.startswith("data: ")
            ]

        with monkeypatch.context() as context:
            context.setattr("app.db.snapshots.latest", empty)
            events = stream()
        assert [e["stage"] for e in events[:-1]] == [1, 2, 3, 4, 5, 6]
        assert "examples" not in events[-1]
        assert events[-1]["status"] == "live"
        cached = stream()
        assert cached[-1]["status"] == "cache"
        assert cached[-1]["snapshot"] == events[-1]["snapshot"]
        assert len(events[-1]["snapshot"]["frames"]) == 4
        snapshot = cached[-1]["snapshot"]

        async def stored_payload():
            from app.db.models import ForecastSnapshot
            from app.db.session import sessions

            async with sessions() as db:
                return (await db.get(ForecastSnapshot, snapshot["id"])).payload

        payload = asyncio.run(stored_payload())
        assert "vividness_bands" not in payload and "outlooks" not in payload["events"][0]
        assert snapshot["vividness_bands"][5] == {
            "lower": 0.6,
            "percent": 60,
            "label": "中等烧到大烧",
            "short_label": "中到大烧",
        }
        assert snapshot["events"][0]["outlooks"]["GFS"]["vividness_short"] == "中等烧"
        url = f"/api/maps/{snapshot['id']}"
        assert client.get(url, params={"preview": True}).json()["preview"] is True
        response = client.get(url)
        assert response.status_code == 200
        assert response.json()["preview"] is False
        assert client.get(url, params={"preview": True}).json() == response.json()
        frames = response.json()["frames"]
        assert len(frames) == len(snapshot["events"]) == 4
        assert all("fire" not in f and "clouds" not in f for f in frames)
        assert all("sunward_pm2_5" not in e for e in snapshot["events"])
        assert all("aod" not in frame and len(frame["glow"]["GFS"]) == 49 for frame in frames)


def test_comparison_radius_from_actual_location_and_grid_boundary(monkeypatch):
    # 所选纬度 30.2° 与网格中心 30° 不同。不要先四舍五入再判断距离。
    lat = 30.2
    monkeypatch.setattr(atlas.settings, "nearby_radius_km", 100)
    monkeypatch.setattr(
        atlas,
        "CITIES",
        {
            "origin": (lat, 120),
            "same": (lat, 120),
            "outside": (lat + math.degrees(100.01 / 6371), 120),
            "inside": (lat + math.degrees(99.99 / 6371), 120),
            "near": (lat, 120.1),
            "off_grid": (31.51, 120),
        },
    )
    assert atlas.comparison_places("origin") == ["near", "inside"]
    monkeypatch.setattr(atlas.settings, "nearby_radius_km", 200)
    assert atlas.comparison_places("origin") == ["near", "inside", "outside"]


def test_map_reserves_nearest_places_without_losing_regional_coverage(monkeypatch):
    monkeypatch.setattr(atlas.settings, "nearby_radius_km", 100)
    for city in ("苏州", "610600"):
        keys = atlas.nearby_places(city)
        assert len(set(keys)) == len(keys) <= atlas.PLACE_LIMIT
        assert keys[:5] == atlas.comparison_places(city)
    assert "运城" in {atlas.LABELS[key] for key in atlas.nearby_places("610600")}


def test_city_forecasts_match_search_and_survive_missing_batch(monkeypatch):
    async def check():
        now = datetime.now(TZ)
        city = "苏州"
        keys = atlas.nearby_places(city)
        assert {"320200", "330522", "320282", "320481", "330500", "341882", "330400"} <= set(keys)
        assert len(keys) <= atlas.PLACE_LIMIT
        target = "330522"
        coords = atlas.CITIES[target]
        fail = False

        async def batch(
            client, locations, endpoint, *, surface=False, air_slots=(), cloud_slots=()
        ):
            if fail and coords in locations:
                return now, []
            stamp, rows = await sample_batch(client, locations, endpoint, surface=surface)
            if coords in locations and endpoint == weather.ENDPOINT and not surface:
                row = await sample()
                for layer in ("mid", "high"):
                    row["hourly"][weather.FIELDS[layer] + "_gfs_global"] = [0] * 72
                rows[locations.index(coords)] = row
            return stamp, rows

        monkeypatch.setattr(atlas, "batch", batch)
        events = weather.events(city, now, await sample())
        frames = await atlas.regional(None, city, events)
        _, data = await batch(None, [coords], weather.ENDPOINT)
        local = weather.events(target, now, data[0])
        await atlas.sunward(None, target, local)
        await atlas.build(None, target, local)
        for frame, event in zip(frames, local, strict=True):
            point = frame.places[target]
            assert point.location == coords
            assert point.glow == {m: v.vividness_index for m, v in event.outlooks.items()}
            assert point.glow["GFS"] == 0 < frame.glow["GFS"][atlas.CENTER]
        fail = True
        fallback = await atlas.regional(None, city, events)
        assert not fallback[0].places and fallback[0].glow == frames[0].glow

    asyncio.run(check())


def test_regional_cpu_runs_off_event_loop(monkeypatch):
    import threading

    loop_thread = threading.get_ident()
    calls = set()

    def capture(name, original):
        def worker(*args):
            assert threading.get_ident() != loop_thread
            calls.add(name)
            return original(*args)

        return worker

    for name in ("regional_plan", "point_forecast"):
        monkeypatch.setattr(atlas, name, capture(name, getattr(atlas, name)))
    monkeypatch.setattr(atlas, "batch", sample_batch)

    async def run():
        events = weather.events("苏州", datetime.now(TZ), await sample())
        assert len(await atlas.regional(None, "苏州", events)) == 4

    asyncio.run(run())
    assert calls == {"regional_plan", "point_forecast"}
