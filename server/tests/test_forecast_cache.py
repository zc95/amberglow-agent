"""用模拟上游和真实快照读写检验连续刷新、回退时效与同城并发。"""

import asyncio
from collections import Counter, OrderedDict
from datetime import datetime, timedelta
from itertools import product
from types import SimpleNamespace
from unittest.mock import AsyncMock

import httpx
import pytest

from app.core.config import settings
from app.db import snapshots
from app.domain.astronomy import TZ
from app.domain.places import city_key
from app.infrastructure import atlas, runs, sky_cache, weather
from app.services import forecast
from tests.test_api import sample, sample_batch


class Station:
    def __init__(self):
        self.now = datetime.now(TZ).replace(hour=12, minute=0, second=0, microsecond=0)
        self.errors = set()
        self.requests = Counter()
        self.surface = {"weather_code": 95, "precipitation_probability": 95, "visibility": 500}
        self.air = {atlas.AOD: 0.16, atlas.PM25: 12.3}
        self.delay = 0

    async def handle(self, req):
        params = req.url.params
        kind = "cloud" if "models" in params else "air" if "domains" in params else "surface"
        self.requests[kind] += 1
        if kind == "cloud":
            await asyncio.sleep(0)
            self.now += timedelta(seconds=self.delay)
        if kind in self.errors:
            return httpx.Response(503)
        if kind == "cloud":
            return httpx.Response(200, json=await sample())
        row = (await sample_batch(None, [(0, 0)], None))[1][0]
        row["hourly_units"].update(
            weather_code="wmo code", precipitation_probability="%", visibility="m"
        )
        values = self.air if kind == "air" else self.surface
        hours = row["hourly"]["time"]
        row["hourly"] = {"time": hours} if values else {}
        for key, v in values.items():
            row["hourly"][key] = v if isinstance(v, list) else [v] * len(hours)
        return httpx.Response(200, json=row)


@pytest.fixture
def station(monkeypatch, isolated_snapshots):
    station = Station()

    class Clock(datetime):
        @classmethod
        def now(cls, tz=None):
            return station.now

    monkeypatch.setattr(settings, "forecast_ttl", 900)
    monkeypatch.setattr(forecast, "datetime", Clock)
    monkeypatch.setattr(
        forecast, "time", SimpleNamespace(monotonic=lambda: station.now.timestamp())
    )
    monkeypatch.setattr(sky_cache, "datetime", Clock)
    monkeypatch.setattr(sky_cache, "_recent", OrderedDict())
    monkeypatch.setattr(atlas, "sunward", AsyncMock())
    return station


async def query(client, city="广州"):
    events = [item async for item in forecast.evaluate(city_key(city), client)]
    stages = [e["stage"] for e in events[:-1]]
    assert stages == list(range(1, stages[-1] + 1))
    return events[-1]


@pytest.mark.parametrize(
    "invalid",
    [
        {},
        {"visibility": [12]},
        {"weather_code": -1, "precipitation_probability": 101},
        {"visibility": True, "weather_code": "95"},
    ],
)
def test_invalid_surface_cannot_erase_storm(station, invalid):
    async def run():
        async with httpx.AsyncClient(transport=httpx.MockTransport(station.handle)) as client:
            station.errors = {"cloud"}
            first = (await query(client))["snapshot"]
            station.now += timedelta(minutes=15)
            station.surface = invalid
            failed = (await query(client))["snapshot"]
            assert not failed.id and failed.stale_sources == ["surface"]
            station.now += timedelta(minutes=1)
            station.errors = {"surface"}
            recovered = (await query(client))["snapshot"]
            assert recovered.id and recovered.cloud_at == station.now
            for snap in (failed, recovered):
                assert snap.surface_at == first.surface_at
                assert snap.stale_until == first.surface_at + timedelta(hours=2)
                assert snap.events[1].surface.precipitation_probability == 95
                assert snap.events[1].shooting.label == "不宜出发"

    asyncio.run(run())


def test_partial_readings_keep_their_own_clocks_and_clear_on_dry_weather(station):
    async def run():
        async with httpx.AsyncClient(transport=httpx.MockTransport(station.handle)) as client:
            first = (await query(client))["snapshot"]
            station.now += timedelta(hours=1)
            # 明早有新降水预报，今晚只有能见度。空气接口仅更新 AOD。
            tomorrow = first.events[2].precipitation_end.hour + 24
            rain = [None] * 72
            rain[tomorrow] = 0
            station.surface = {"visibility": 0, "precipitation_probability": rain}
            station.air = {atlas.AOD: 0}
            mixed = (await query(client))["snapshot"]
            assert mixed.events[2].surface.precipitation_probability == 0
            assert mixed.surface_at == mixed.frames[0].air_at == station.now
            assert mixed.stale_sources == ["surface", "air"]
            assert mixed.stale_at == {"surface": first.surface_at, "air": first.frames[0].air_at}
            assert mixed.stale_until == first.surface_at + timedelta(hours=2)
            saved = await snapshots.by_id(mixed.id)
            assert saved == mixed and saved.events[1].surface.visibility_m == 0
            assert saved.events[1].surface.precipitation_probability == 95
            assert saved.events[1].surface.precipitation_type == "雷暴"
            assert saved.events[1].aod == 0 and saved.events[1].surface.pm2_5 == 12.3

            # 第二次刷新全部失败，不能把旧字段的截止时间推迟到最新批次。
            station.errors = {"surface", "air"}
            station.now += timedelta(minutes=30)
            again = (await query(client))["snapshot"]
            assert again.stale_until == mixed.stale_until
            station.now = mixed.stale_until
            expired = (await query(client))["snapshot"]
            assert expired.events[1].surface.precipitation_probability is None
            assert expired.events[1].surface.precipitation_type is None
            assert expired.events[1].surface.pm2_5 is None
            assert expired.events[2].surface.precipitation_probability == 0
            assert expired.events[1].surface.visibility_m == expired.events[1].aod == 0
            assert expired.stale_until == mixed.surface_at + timedelta(hours=2)
            station.errors.clear()
            station.now += timedelta(minutes=15)
            station.surface = {
                "visibility": 10000,
                "weather_code": 0,
                "precipitation_probability": 0,
            }
            station.air = {atlas.AOD: 0, atlas.PM25: 0}
            dry = (await query(client))["snapshot"]
            assert not dry.stale_sources and dry.stale_until is None
            assert dry.events[1].surface.fog is False
            assert dry.events[1].surface.precipitation_type is None
            assert dry.events[1].surface.pm2_5 == 0
            assert (await snapshots.by_id(first.id)).events[1].surface.precipitation_type == "雷暴"

    asyncio.run(run())


@pytest.mark.parametrize("invalid", [{}, {atlas.AOD: [0.5]}, {atlas.AOD: -1, atlas.PM25: True}])
def test_air_grid_and_snapshot_reject_empty_response(station, invalid):
    async def run():
        async with httpx.AsyncClient(transport=httpx.MockTransport(station.handle)) as client:
            first = (await query(client))["snapshot"]
            cached = sky_cache._recent.copy()
            assert len(cached) == 1
            station.now += timedelta(hours=1)
            station.air = invalid
            for _ in range(2):
                snap = (await query(client))["snapshot"]
                assert snap.stale_sources == ["air"]
                assert snap.frames[0].air_at == first.frames[0].air_at
                assert snap.events[1].aod == 0.16 and snap.events[1].surface.pm2_5 == 12.3
                assert sky_cache._recent == cached
            assert station.requests["air"] == 2
            station.now += timedelta(hours=1)
            expired = (await query(client))["snapshot"]
            assert expired.frames[0].air_at is None
            assert expired.events[1].aod is expired.events[1].surface.pm2_5 is None
            assert "air" not in expired.stale_sources

    asyncio.run(run())


@pytest.mark.parametrize("phase", ["network", "commit"])
def test_expiry_while_waiting_never_returns_expired_snapshot(station, monkeypatch, phase):
    async def run():
        async with httpx.AsyncClient(transport=httpx.MockTransport(station.handle)) as client:
            first = (await query(client))["snapshot"]
            station.now += timedelta(hours=2, seconds=-1)
            station.errors = {"cloud"}
            if phase == "network":
                station.delay = 3
            else:
                save = snapshots.save

                async def slow_save(*args):
                    await save(*args)
                    station.now += timedelta(seconds=3)

                monkeypatch.setattr(snapshots, "save", slow_save)
            result = await query(client)
            snap = result["snapshot"]
            assert station.now >= first.cloud_at + timedelta(hours=2)
            assert snap.surface_at == first.cloud_at + timedelta(hours=2, seconds=-1)
            assert result["status"] == "unavailable"
            assert not snap.id and snap.cloud_at is None and not snap.frames
            assert snap.events[1].shooting.label == "不宜出发"
            assert snap.stale_until is None
            assert station.requests["cloud"] == 2

    asyncio.run(run())


@pytest.mark.parametrize("cloud,surface,air", list(product((True, False), repeat=3)))
def test_independent_source_failures_and_recovery(station, cloud, surface, air):
    async def run():
        async with httpx.AsyncClient(transport=httpx.MockTransport(station.handle)) as client:
            first = (await query(client))["snapshot"]
            station.now += timedelta(hours=1)
            names = ["cloud", "surface", "air"]
            failures = [
                name for name, fail in zip(names, (cloud, surface, air), strict=True) if fail
            ]
            station.errors = set(failures)
            station.surface["weather_code"] = 0
            station.surface["precipitation_probability"] = 0
            station.air[atlas.PM25] = 0
            changed = (await query(client))["snapshot"]
            assert changed.stale_sources == failures
            assert changed.cloud_at == (first.cloud_at if cloud else station.now)
            assert changed.surface_at == (first.surface_at if surface else station.now)
            assert changed.frames[0].air_at == (first.frames[0].air_at if air else station.now)
            ground = changed.events[1].surface
            assert ground.precipitation_type == ("雷暴" if surface else None)
            assert ground.pm2_5 == (12.3 if air else 0)
            assert await snapshots.by_id(changed.id) == changed
            station.now += timedelta(hours=1)
            station.errors.clear()
            restored = (await query(client))["snapshot"]
            assert not restored.stale_sources and restored.stale_until is None
            assert restored.events[1].surface.precipitation_type is None

    asyncio.run(run())


@pytest.mark.parametrize("outage", [False, True])
def test_shared_task_including_failure_and_cancellation(station, outage):
    async def run():
        started, release = asyncio.Event(), asyncio.Event()

        async def blocked(req):
            if "models" in req.url.params:
                started.set()
                await release.wait()
            return await station.handle(req)

        station.errors = {"cloud"} if outage else set()
        async with httpx.AsyncClient(transport=httpx.MockTransport(blocked)) as client:
            first = asyncio.create_task(query(client))
            await asyncio.wait_for(started.wait(), 3)
            others = [asyncio.create_task(query(client)) for _ in range(4)]
            await asyncio.sleep(0)
            first.cancel()
            with pytest.raises(asyncio.CancelledError):
                await first
            release.set()
            results = await asyncio.gather(*others)
            assert station.requests["cloud"] == station.requests["surface"] == 1
            assert all(result == results[0] for result in results)
            assert results[0]["status"] == ("unavailable" if outage else "live")
            assert not forecast._flights
            station.errors.clear()
            assert (await query(client))["snapshot"].id
            assert station.requests["cloud"] == (2 if outage else 1)
            assert station.requests["surface"] == 1

    asyncio.run(run())


def test_wrong_units_and_incomplete_clouds_do_not_replace_observations(station):
    async def run():
        broken = False

        async def handler(req):
            response = await station.handle(req)
            if not broken:
                return response
            data = response.json()
            # 同时损坏近地和空气的单位，云量只剩低云。
            for name in data["hourly_units"]:
                if not name.startswith("cloud_cover_low"):
                    data["hourly_units"][name] = "wrong"
            return httpx.Response(200, json=data)

        async with httpx.AsyncClient(transport=httpx.MockTransport(handler)) as client:
            first = (await query(client))["snapshot"]
            station.now += timedelta(hours=1)
            broken = True
            stale = (await query(client))["snapshot"]
            assert stale.stale_sources == ["cloud", "surface", "air"]
            assert stale.fetched_at == first.fetched_at
            assert stale.events[1].surface == first.events[1].surface
            assert stale.events[1].aod == first.events[1].aod
            assert (await query(client))["snapshot"].id == stale.id

    asyncio.run(run())


@pytest.mark.parametrize("missing", [atlas.AOD, atlas.PM25])
@pytest.mark.parametrize("warm", [False, True])
def test_partial_air_retries_in_same_batch_after_backoff(station, monkeypatch, missing, warm):
    """冷启动缺字段和已有旧值的重试都需穿透不完整的格点，补齐后恢复批次复用。"""

    async def run():
        async with httpx.AsyncClient(transport=httpx.MockTransport(station.handle)) as client:
            if warm:
                first = (await query(client))["snapshot"]
                station.now += timedelta(minutes=65)
            t = int(station.now.timestamp())
            batches = runs.Batches(dict.fromkeys(runs.AIR, runs.Run(t - 7200, t - 900, 43200)))
            monkeypatch.setattr(runs, "current", AsyncMock(return_value=batches))
            # 仅今晚一个字段缺报；其他场次有完整值，也不能阻止补查。
            hours = (await sample())["hourly"]["time"]
            slot = weather.events(city_key("广州"), station.now, None)[1].valid_at
            values = [0.0] * len(hours)
            values[hours.index(slot.strftime("%Y-%m-%dT%H:00"))] = None
            station.air = {atlas.AOD: 0, atlas.PM25: 0, missing: values}
            mixed = (await query(client))["snapshot"]
            assert mixed.stale_sources == (["air"] if warm else [])
            if warm:
                assert mixed.stale_at["air"] == first.frames[0].air_at
            assert mixed.events[2].aod == mixed.events[2].surface.pm2_5 == 0
            calls = station.requests.copy()
            station.air = {atlas.AOD: 1.3, atlas.PM25: 85}
            station.now += timedelta(seconds=forecast.RETRY_SECONDS - 1)
            assert (await query(client))["snapshot"].id == mixed.id
            assert station.requests == calls
            station.now += timedelta(seconds=1)
            restored = (await query(client))["snapshot"]
            assert station.requests == calls + Counter(air=1)
            assert restored.events[1].aod == 1.3 and restored.events[1].surface.pm2_5 == 85
            assert restored.frames[0].air_at == station.now
            assert not restored.stale_sources and not restored.events[1].carried_at
            station.now += timedelta(minutes=2)
            assert (await query(client))["snapshot"].id == restored.id
            assert station.requests == calls + Counter(air=1)

    asyncio.run(run())


def test_cloud_outage_keeps_air_for_recovery_without_exposing_private_data(station):
    async def run():
        start = station.now
        station.surface = {"weather_code": 0, "visibility": 20000, "precipitation_probability": 0}
        async with httpx.AsyncClient(transport=httpx.MockTransport(station.handle)) as client:
            await query(client)
            station.now = start + timedelta(minutes=90)
            station.errors = {"cloud"}
            station.air = {atlas.AOD: 1.6, atlas.PM25: 120}
            before = (await query(client))["snapshot"]
            assert before.frames[0].air_at == station.now
            for minutes in (120, 135):
                station.now = start + timedelta(minutes=minutes)
                hidden = (await query(client))["snapshot"]
                assert not hidden.id and not hidden.frames and not hidden.stale_sources
                assert hidden.events[1].aod is hidden.events[1].surface.pm2_5 is None
                assert hidden.surface_at == station.now
            # 模拟进程重启，恢复只能依靠落库的读数和原始时间。
            sky_cache._recent.clear()
            forecast._retry.clear()
            station.now = start + timedelta(minutes=151)
            station.errors = {"air"}
            snap = (await query(client))["snapshot"]
            assert snap.id and snap.stale_sources == ["air"]
            assert snap.frames[0].air_at == before.frames[0].air_at
            assert snap.stale_until == start + timedelta(minutes=210)
            assert snap.events[1].aod == 1.6 and snap.events[1].surface.pm2_5 == 120
            assert snap.events[1].outlooks == before.events[1].outlooks
            assert await snapshots.by_id(snap.id) == snap
            station.now = snap.stale_until
            expired = (await query(client))["snapshot"]
            assert expired.frames[0].air_at is None and not expired.stale_sources
            assert expired.events[1].aod is expired.events[1].surface.pm2_5 is None

    asyncio.run(run())


@pytest.mark.parametrize("warm", [False, True])
def test_finished_morning_alone_cannot_replace_future_clouds(station, warm):
    async def run():
        morning_only = False

        async def handler(req):
            response = await station.handle(req)
            if not morning_only or "models" not in req.url.params:
                return response
            data = response.json()
            data["hourly"] = {k: v[:12] for k, v in data["hourly"].items()}
            return httpx.Response(200, json=data)

        async with httpx.AsyncClient(transport=httpx.MockTransport(handler)) as client:
            if warm:
                first = (await query(client))["snapshot"]
                station.now += timedelta(minutes=16)
            morning_only = True
            failed = await query(client)
            snap = failed["snapshot"]
            assert snap.events[0].end <= station.now < snap.events[1].end
            if warm:
                assert failed["status"] == "stale" and snap.cloud_at == first.cloud_at
                assert [e.models for e in snap.events] == [e.models for e in first.events]
            else:
                assert failed["status"] == "unavailable" and not snap.id
            assert snap.events[1].shooting.label == "不宜出发"
            morning_only = False
            station.now += timedelta(minutes=1)
            restored = (await query(client))["snapshot"]
            assert restored.cloud_at == station.now and not restored.stale_sources
            assert all(e.vividness_index is not None for e in restored.events[1:])

    asyncio.run(run())


def test_cached_clouds_rechecked_when_only_valid_scene_ends(station):
    async def run():
        city = city_key("广州")
        morning = weather.events(city, station.now, None)[0]
        station.now = morning.end - timedelta(seconds=1)

        async def handler(req):
            response = await station.handle(req)
            if "models" in req.url.params and station.requests["cloud"] == 1:
                data = response.json()
                data["hourly"] = {k: v[:12] for k, v in data["hourly"].items()}
                return httpx.Response(200, json=data)
            return response

        async with httpx.AsyncClient(transport=httpx.MockTransport(handler)) as client:
            first = (await query(client))["snapshot"]
            assert first.id and first.events[1].vividness_index is None
            station.now = morning.end
            current = (await query(client))["snapshot"]
            assert station.requests["cloud"] == 2 and current.id != first.id
            assert current.events[1].vividness_index is not None

    asyncio.run(run())


@pytest.mark.parametrize("partial", [False, True])
def test_grid_retains_valid_coordinates_and_retries_only_missing_point(station, partial):
    async def run():
        sizes = []

        async def handler(req):
            count = len(req.url.params["latitude"].split(","))
            sizes.append(count)
            payload = (await station.handle(req)).json()
            if count == 1:
                return httpx.Response(200, json=payload)
            hourly = dict(payload["hourly"]) if partial else {}
            hourly.pop(atlas.AOD, None)
            return httpx.Response(200, json=[payload, {**payload, "hourly": hourly}, payload])

        async with httpx.AsyncClient(transport=httpx.MockTransport(handler)) as client:
            coords = [(30, 110), (31, 111), (32, 112)]
            _, rows = await atlas.batch(client, coords, atlas.AIR, air_slots=(station.now,))
            assert [bool(r) for r in rows] == [True, partial, True]
            with sky_cache.map_details(cache_only=True):
                _, preview = await atlas.batch(client, coords, atlas.AIR, air_slots=(station.now,))
                assert preview == rows and sizes == [3]
            _, rows = await atlas.batch(client, coords, atlas.AIR, air_slots=(station.now,))
            assert all(rows) and sizes == [3, 1]
            assert atlas.aerosol(rows[1], station.now) == station.air[atlas.AOD]

    asyncio.run(run())


def test_overlapping_cities_are_independent_and_failed_task_is_released(station, monkeypatch):
    async def run():
        started, release = asyncio.Event(), asyncio.Event()
        latest = snapshots.latest

        async def load(city):
            if city == city_key("广州") and not release.is_set():
                started.set()
                await release.wait()
                raise RuntimeError("database unavailable")
            return await latest(city)

        monkeypatch.setattr(snapshots, "latest", load)
        async with httpx.AsyncClient(transport=httpx.MockTransport(station.handle)) as client:
            waiting = [asyncio.create_task(query(client)) for _ in range(2)]
            await asyncio.wait_for(started.wait(), 3)
            other = await asyncio.wait_for(query(client, "成都"), 3)
            assert other["snapshot"].city == city_key("成都")
            release.set()
            results = await asyncio.gather(*waiting, return_exceptions=True)
            assert all(isinstance(r, RuntimeError) for r in results)
            assert not forecast._flights
            assert (await query(client))["snapshot"].city == city_key("广州")

    asyncio.run(run())


def test_cloud_grid_partial_retry_and_recovery(station):
    """正常、单模式缺测、错误时次、恢复。未受影响的相邻格点不得重取。"""

    async def run():
        coords = [(31.0, 120.0), (31.5, 120.0)]
        slot = station.now
        calls = []

        async def handle(req):
            points = req.url.params["latitude"].split(",")
            calls.append(len(points))
            rows = [await sample() for _ in points]
            if len(calls) == 1:
                rows[0]["hourly_units"]["cloud_cover_low_ecmwf_ifs025"] = "invalid"
            if len(calls) == 2:
                rows[0]["hourly"]["time"] = ["wrong time"]
            return httpx.Response(200, json=rows)

        async with httpx.AsyncClient(transport=httpx.MockTransport(handle)) as client:

            async def read():
                return await atlas.batch(client, coords, weather.ENDPOINT, cloud_slots=(slot,))

            first, rows = await read()
            assert atlas.sample(rows[0], slot)["GFS"].low == 13
            assert atlas.sample(rows[0], slot)["ECMWF"].low is None
            station.now += timedelta(seconds=59)
            assert (await read())[0] == first and calls == [2]
            station.now += timedelta(seconds=1)
            _, rows = await read()
            assert atlas.sample(rows[0], slot)["GFS"].low == 13
            assert next(v[0] for k, v in sky_cache._recent.items() if k[1] == coords[0]) == first
            _, rows = await read()
            assert atlas.sample(rows[0], slot)["ECMWF"].low == 13
            assert calls == [2, 1, 1]
            station.now += timedelta(days=1)
            await read()
            assert calls[-1] == 2

    asyncio.run(run())


def test_cloud_grid_invalid_refresh_never_poison_cache(station):
    async def run():
        slot = station.now
        responses = [
            await sample(),
            {"hourly": {"time": ["bad"]}, "utc_offset_seconds": 28800},
            await sample(),
        ]
        async with httpx.AsyncClient(
            transport=httpx.MockTransport(lambda req: httpx.Response(200, json=responses.pop(0)))
        ) as client:

            async def read():
                return await atlas.batch(
                    client, [(31.0, 120.0)], weather.ENDPOINT, cloud_slots=(slot,)
                )

            await read()
            previous = sky_cache._recent.copy()
            station.now += timedelta(hours=2)
            assert not (await read())[1] and sky_cache._recent == previous
            _, rows = await read()
            assert atlas.sample(rows[0], slot)["GFS"].low == 13 and not responses

    asyncio.run(run())


@pytest.mark.parametrize("failure", ["503", "timeout", "invalid"])
def test_region_retains_valid_grid_when_one_point_retry_fails(station, failure):
    async def run():
        city = "320500"
        coords = atlas.grid(city)
        events = weather.events(city, station.now, await sample())
        calls = []

        async def handle(req):
            count = len(req.url.params["latitude"].split(","))
            calls.append(count)
            if len(calls) == 2:
                if failure == "timeout":
                    raise httpx.ReadTimeout("timeout", request=req)
                if failure == "invalid":
                    return httpx.Response(200, json=[])
                return httpx.Response(503)
            row = await sample()
            rows = [row] * count
            if len(calls) == 1:
                rows[0] = await sample()
                rows[0]["hourly_units"]["cloud_cover_low_ecmwf_ifs025"] = "invalid"
            return httpx.Response(200, json=rows)

        async with httpx.AsyncClient(transport=httpx.MockTransport(handle)) as client:
            start, _ = await atlas.batch(
                client, coords, weather.ENDPOINT, cloud_slots=atlas.sampling_hours(events)
            )
            station.now += timedelta(seconds=61)
            frames = await atlas.regional(client, city, events, preview=True)
            assert calls == [49, 1]
            assert len(frames) == 4
            for frame in frames:
                assert frame.cloud_at == start
                assert all(v is not None for v in frame.glow["GFS"])
                assert frame.glow["ECMWF"][0] is None
                assert all(v is not None for v in frame.glow["ECMWF"][1:])
            recovered = await atlas.regional(client, city, events, preview=True)
            assert all(f.glow["ECMWF"][0] is not None for f in recovered)
            assert calls == [49, 1, 1]

    asyncio.run(run())


@pytest.mark.parametrize(
    ("start_hour", "age", "expired"),
    [(12, 0, False), (12, 3599, True), (23, 1, True)],
    ids=["fresh", "ttl", "midnight"],
)
def test_grid_retry_keeps_positions_but_never_extends_validity(station, start_hour, age, expired):
    async def run():
        station.now = station.now.replace(hour=start_hour, minute=59, second=58)
        coords = [(31.0, 120.0), (31.5, 120.0)]
        slot = station.now.replace(minute=0, second=0)
        row = await sample()

        async def handle(req):
            if req.url.params["latitude"] == "31.5000":
                return httpx.Response(200, json=row)
            assert req.url.params["latitude"] == "31.0000"
            station.now += timedelta(seconds=2)
            return httpx.Response(503)

        async with httpx.AsyncClient(transport=httpx.MockTransport(handle)) as client:
            first, cached = await atlas.batch(
                client, coords[1:], weather.ENDPOINT, cloud_slots=(slot,)
            )
            assert cached == [row]
            station.now += timedelta(seconds=age)
            stamp, rows = await atlas.batch(client, coords, weather.ENDPOINT, cloud_slots=(slot,))
            if expired:
                assert not rows
            else:
                assert stamp == first and rows == [{}, row]

    asyncio.run(run())


@pytest.mark.parametrize("available", [True, False])
def test_region_timestamp_includes_direction_clouds_only_when_present(
    station, monkeypatch, available
):
    city = "320500"
    cells = atlas.grid(city)
    monkeypatch.setattr(atlas, "PLACE_LIMIT", 0)
    now = station.now
    earlier = now - timedelta(minutes=40)

    async def run():
        events = weather.events(city, now, await sample())

        async def batch(client, locations, endpoint, **kwargs):
            if endpoint != weather.ENDPOINT or kwargs.get("surface"):
                return earlier - timedelta(minutes=10), []
            if locations == cells:
                return now, [await sample()] * len(cells)
            return earlier, [await sample()] * len(locations) if available else []

        monkeypatch.setattr(atlas, "batch", batch)
        frames = await atlas.regional(None, city, events)
        assert {frame.cloud_at for frame in frames} == {earlier if available else now}

    asyncio.run(run())


def test_agent_reports_only_this_events_carried_readings(station, monkeypatch):
    from app.agent.tools import forecast as tool

    monkeypatch.setattr(tool, "datetime", forecast.datetime)

    def read(snap, index):
        event = snap.events[index]
        return tool.get_forecast(
            snap, tool.ForecastArgs(day=event.day, period=event.period, forecast_model="GFS")
        )

    async def run():
        async with httpx.AsyncClient(transport=httpx.MockTransport(station.handle)) as client:
            first = (await query(client))["snapshot"]
            original = station.now.isoformat(timespec="minutes")
            station.now += timedelta(hours=1)
            updated = station.now.isoformat(timespec="minutes")
            station.surface = {
                "visibility": 8000,
                "precipitation_probability": [None] * 24 + [0] * 48,
                "weather_code": [None] * 24 + [0] * 48,
            }
            station.air = {atlas.AOD: 0}
            current = (await query(client))["snapshot"]
            assert current.id != first.id
            saved = await snapshots.by_id(current.id)
            evening, morning = read(saved, 1), read(saved, 2)
            assert evening["source_fetched_at"] == dict.fromkeys(
                ("cloud", "surface", "air"), updated
            )
            assert evening["precipitation_probability_pct"] == 95
            assert evening["visibility_m"] == 8000
            assert evening["carried_at"] == dict.fromkeys(
                ("precipitation_type", "precipitation_probability_pct", "fog", "pm2_5_ug_m3"),
                original,
            )
            assert morning["stale_sources"] == ["air"]
            assert morning["carried_at"] == {"pm2_5_ug_m3": original}
            assert morning["precipitation_probability_pct"] == morning["aod"] == 0
            assert read(first, 1)["carried_at"] == {}
            station.errors.add("cloud")
            station.now += timedelta(minutes=16)
            stale = read((await query(client))["snapshot"], 2)
            assert "cloud" in stale["stale_sources"]
            assert stale["source_fetched_at"]["cloud"] == updated

    asyncio.run(run())
