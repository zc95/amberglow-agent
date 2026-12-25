import asyncio
import json
from datetime import datetime

from fastapi.testclient import TestClient

from app.domain.astronomy import TZ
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
        original = event.vividness_by_model
        event.models["GFS"].low = 98
        monkeypatch.setattr(atlas, "batch", sample_batch)
        frames = await atlas.build(None, event.city, events)
        assert not frames[2].fire and not frames[2].aod
        maps = await atlas.regional(None, event.city, events, "cloud")
        assert maps[2].clouds["GFS"]["low"][atlas.CENTER] == 13
        for name, value in original.items():
            assert maps[2].glow[name] == [value] * atlas.SIZE**2
        assert maps[2].location == atlas.CITIES[event.city]
        assert event.models["GFS"].low == 98
        assert event.aod == 0.16
        assert event.surface.pm2_5 == event.sunward_pm2_5 == 12.3
        # GFS 前后均为 56.55，中心为 1.3，加权得到 28.925。
        assert event.for_model("GFS").vividness_index == 0.289
        assert event.vividness_index == round(original["ECMWF"], 3)
        assert event.outlooks["ECMWF"].shooting.label != event.outlooks["GFS"].shooting.label
        for hour in event.trend[1:4]:
            hour.models["GFS"].low = 98
        assert event.vividness_index == round(original["ECMWF"], 3)
        assert event.for_model("GFS").vividness_index == 0.013
        event.trend[1].models["ECMWF"].high = None
        assert event.vividness_index is None
        assert event.outlooks["GFS"].vividness_index == 0.013
        for index in (1, 2, 3):
            event.trend[index].models["ECMWF"].high = 0
        _, rows = await sample_batch(None, None, None)
        row = rows[0]
        row["hourly"][atlas.AOD][event.valid_at.hour + 24] = 0
        assert atlas.aerosol(row, event.valid_at) == 0
        row["hourly_units"][atlas.AOD] = "%"
        assert atlas.aerosol(row, event.valid_at) is None
        assert atlas.aerosol({}, event.valid_at) is None

        async def no_air(client, city, endpoint):
            if endpoint == atlas.AIR:
                return datetime.now(TZ), []
            return await sample_batch(client, city, endpoint)

        monkeypatch.setattr(atlas, "batch", no_air)
        frame = (await atlas.build(None, event.city, events))[2]
        assert frame.cloud_at is None and frame.air_at is None and not frame.aod
        assert event.aod is None and event.vividness
        assert event.surface.pm2_5 is None and event.sunward_pm2_5 is None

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
    assert atlas.sunward_cell(90) == atlas.CENTER + 1
    assert atlas.sunward_cell(240) == atlas.CENTER + atlas.SIZE - 1
    assert atlas.sunward_cell(359) == atlas.CENTER - atlas.SIZE


def test_stages_then_cache(monkeypatch):
    asyncio.run(setup())
    monkeypatch.setattr(weather, "request", sample)
    monkeypatch.setattr(atlas, "batch", sample_batch)

    async def empty(city):
        return None

    with TestClient(app) as client:

        def stream():
            resp = client.get("/api/evaluation/上海")
            assert resp.headers["content-type"].startswith("text/event-stream")
            return [
                json.loads(line[6:]) for line in resp.text.splitlines() if line.startswith("data: ")
            ]

        with monkeypatch.context() as context:
            context.setattr("app.db.snapshots.latest", empty)
            events = stream()
        assert [e["stage"] for e in events[:-1]] == [1, 2, 3, 4, 5, 6]
        assert events[-1]["status"] == "live"
        cached = stream()
        assert cached[-1]["status"] == "cache"
        assert cached[-1]["snapshot"] == events[-1]["snapshot"]
        assert len(events[-1]["snapshot"]["frames"]) == 6


def test_nearby_matches_map_and_does_not_extrapolate(monkeypatch):
    from app.agent.tools.nearby import interpolate

    event = weather.events("320506", datetime.now(TZ), asyncio.run(sample()))[3].for_model("GFS")
    monkeypatch.setattr(atlas, "batch", sample_batch)
    frame = asyncio.run(atlas.regional(None, event.city, [event], "cloud"))[0]
    frame.glow["GFS"] = [0.0] * 49
    frame.glow["GFS"][30] = 0.2625
    assert interpolate(frame, event, frame.location) == event.vividness_index
    assert round(interpolate(frame, event, (31, 120.75 - 7 / 12)), 4) == 0.2625
    assert interpolate(frame, event, (39, 116)) is None
    frame.glow["GFS"] = [None] * 49
    assert interpolate(frame, event, frame.center) is None
