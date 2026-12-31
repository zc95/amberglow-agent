import asyncio
import time
from collections import Counter, OrderedDict, deque
from datetime import datetime, timedelta

import httpx
import pytest

from app.agent.tools.forecast import ForecastArgs, get_forecast
from app.db import snapshots
from app.domain.astronomy import TZ
from app.infrastructure import atlas, runs, sky_cache
from app.services import forecast as forecast_service
from tests.test_api import sample_batch, setup


def test_shared_metadata_and_release_delay(monkeypatch):
    monkeypatch.setattr(sky_cache, "_calls", deque())
    monitor = runs.Monitor()
    now = int(time.time())
    old = runs.Run(now - 24000, now - 7200, 21600)
    new = runs.Run(now - 2400, now - 900, 21600)
    models = dict.fromkeys(runs.DOMAINS, old)
    requests = []

    async def handler(request):
        name = request.url.path.split("/")[2]
        requests.append(name)
        item = models.get(name)
        if not item:
            return httpx.Response(503)
        return httpx.Response(
            200,
            json={
                "last_run_initialisation_time": item.initial,
                "last_run_availability_time": item.available,
                "update_interval_seconds": item.interval,
            },
        )

    async def check():
        async with httpx.AsyncClient(
            transport=httpx.MockTransport(handler), event_hooks={"request": [sky_cache.reserve]}
        ) as client:
            results = await asyncio.gather(*(monitor.current(client) for _ in range(15)))
            assert all(b.models == models for b in results)
            assert Counter(requests) == Counter(runs.DOMAINS)
            assert not sky_cache._calls
            models[runs.GFS[0]] = new
            models["ecmwf_ifs025"] = runs.Run(new.initial, now - 1, 21600)
            monitor.next_check = 0
            waiting = await monitor.current(client)
            assert all(r == old for r in waiting.models.values())
            models[runs.GFS[1]] = new
            models.pop("cams_global")
            monitor.next_check = 0
            released = await monitor.current(client)
            assert released.models[runs.GFS[0]] == new
            assert released.models["ecmwf_ifs025"] == old
            assert "cams_global" not in released.models
            assert len(requests) == 12

    asyncio.run(check())


# 模拟批次元数据缺失的情况，分别检查短期复用与北京时间跨日失效。
def test_fallback_ttl_and_day_boundary():
    now = datetime(2026, 12, 24, 12, tzinfo=TZ)
    stamp = now - timedelta(minutes=20)
    offline = runs.Batches({})
    assert not offline.reusable(stamp, now, runs.CLOUD, 900)
    assert offline.reusable(stamp, now, runs.AIR, 3600)
    item = runs.Run(1, int(stamp.timestamp()) - 7200, 21600)
    same = runs.Batches(dict.fromkeys(runs.DOMAINS, item))
    assert same.reusable(stamp, now, runs.CLOUD, 900)
    assert not same.reusable(stamp, now + timedelta(days=1), runs.CLOUD, 900)
    assert not same.reusable(now + timedelta(seconds=1), now, runs.AIR, 3600)


def test_only_due_sources_refresh(monkeypatch):
    now = datetime.now(TZ).replace(hour=12, minute=0, second=0, microsecond=0)

    class Clock(datetime):
        @classmethod
        def now(cls, tz=None):
            return now

    monkeypatch.setattr(forecast_service, "_retry", {})
    monkeypatch.setattr(forecast_service, "datetime", Clock)
    monkeypatch.setattr(sky_cache, "datetime", Clock)
    monkeypatch.setattr(sky_cache, "_recent", OrderedDict())
    base = int(now.timestamp())
    models = dict.fromkeys(runs.DOMAINS, runs.Run(base - 21600, base - 7200, 21600))

    async def current(client):
        return runs.Batches(models)

    monkeypatch.setattr(runs, "current", current)

    counts = Counter()
    fail = False

    async def handler(request):
        params = request.url.params
        size = len(params["latitude"].split(","))
        source = "air" if "domains" in params else "cloud" if "models" in params else "surface"
        counts[source] += 1
        if fail and source == "surface":
            return httpx.Response(503)
        _, rows = await sample_batch(None, [(0, 0)] * size, None)
        row = rows[0]
        row["hourly"]["visibility"] = [1000 * counts["surface"]] * 72
        row["hourly_units"]["visibility"] = "m"
        row["hourly"][atlas.PM25] = [10 * counts["air"]] * 72
        return httpx.Response(200, json=row if size == 1 else rows)

    async def check():
        nonlocal now, fail
        await setup()
        async with httpx.AsyncClient(transport=httpx.MockTransport(handler)) as client:

            async def query():
                return [item async for item in forecast_service.evaluate("110105", client)][-1]

            first = (await query())["snapshot"]
            assert set(first.reference_runs) == {"GFS", "ECMWF", "CAMS"}
            legacy = first.model_validate(
                first.model_dump(exclude={"cloud_at", "surface_at", "reference_runs"})
            )
            forecast_service.source_times(legacy, runs.Batches(models))
            assert legacy.reference_runs == first.reference_runs
            assert legacy.surface_at == legacy.cloud_at == first.fetched_at
            now += timedelta(minutes=2)
            hit = await query()
            assert hit["status"] == "cache" and hit["snapshot"].id == first.id
            assert counts == {"cloud": 2, "surface": 1, "air": 1}
            now += timedelta(minutes=14)
            near = (await query())["snapshot"]
            assert near.surface_at == now and near.cloud_at == first.cloud_at
            assert near.events[0].surface.visibility_m == 2000
            assert near.events[0].surface.pm2_5 == 10
            assert counts == {"cloud": 2, "surface": 2, "air": 1}
            now += timedelta(minutes=1)
            models["ecmwf_ifs025"] = runs.Run(base, base + 300, 21600)
            clouds = (await query())["snapshot"]
            assert clouds.cloud_at == now and clouds.surface_at == near.surface_at
            assert clouds.events[0].surface == near.events[0].surface
            assert counts == {"cloud": 4, "surface": 2, "air": 1}
            now += timedelta(minutes=1)
            models["cams_global"] = runs.Run(base, base + 400, 43200)
            air = (await query())["snapshot"]
            assert air.frames[0].air_at == now
            assert air.events[0].surface.pm2_5 == 20 and air.events[0].surface.visibility_m == 2000
            assert counts == {"cloud": 4, "surface": 2, "air": 2}
            assert (await snapshots.by_id(first.id)).events[0].surface.pm2_5 == 10

            async def maps():
                return await atlas.regional(client, air.city, air.events)

            # 太阳方向随日期变化，图外格点可能超过一批。以一次冷加载为基准核对并发去重。
            sky_cache._recent.clear()
            before_map = counts.copy()
            await maps()
            first_map = counts.copy()
            cloud_batches = first_map["cloud"] - before_map["cloud"]
            assert cloud_batches >= 3  # 网格、方向格和地点
            now += timedelta(hours=2)
            await maps()
            assert counts["cloud"] == first_map["cloud"]
            assert counts["surface"] == first_map["surface"] + 2  # 规则网格和地点各一批
            models["ecmwf_ifs025"] = runs.Run(base + 1200, base + 1800, 21600)
            await asyncio.gather(maps(), maps())
            assert counts["cloud"] == first_map["cloud"] + cloud_batches
            last = (await query())["snapshot"]
            now += timedelta(minutes=16)
            fail = True
            before = counts["surface"]
            for _ in range(2):
                stale = await query()
                assert stale["status"] == "stale"
                shown = stale["snapshot"]
                saved = await snapshots.by_id(shown.id)
                args = ForecastArgs(day=shown.events[2].day, period="morning", forecast_model="GFS")
                assert (
                    get_forecast(saved, args)["stale_sources"] == shown.stale_sources == ["surface"]
                )
                assert shown.fetched_at == last.fetched_at
            assert counts["surface"] == before + 1
            assert (await snapshots.by_id(last.id)).stale_sources == []
            assert (await query())["snapshot"].id == shown.id
            fail = False
            forecast_service._retry.clear()
            restored = (await query())["snapshot"]
            assert restored.id != shown.id and not restored.stale_sources

    asyncio.run(check())


def test_partial_refresh_preserves_source_time_and_discards_expired_data(monkeypatch):
    from unittest.mock import AsyncMock

    from app.infrastructure import weather
    from tests.test_api import sample

    async def run():
        now = datetime.now(TZ).replace(hour=15)
        stamp = now - timedelta(minutes=30)
        due = forecast_service.Update(True, True, True)
        data = await sample()
        first = forecast_service.prepare_snapshot("苏州", stamp, None, due, data, {"hourly": {}})
        first.events[0].surface.visibility_m = 1200

        async def air(*args):
            _, rows = await sample_batch(None, [(0, 0)], None)
            return stamp, rows

        monkeypatch.setattr(atlas, "batch", air)
        first.frames = await atlas.build(None, first.city, first.events)
        monkeypatch.setattr(atlas, "batch", AsyncMock(return_value=(None, [])))
        monkeypatch.setattr(atlas, "sunward", AsyncMock())
        monkeypatch.setattr(snapshots, "save", AsyncMock())
        monkeypatch.setattr(forecast_service, "_retry", {})
        for t in [now, stamp + timedelta(hours=2)]:
            fresh = forecast_service.prepare_snapshot(first.city, t, first, due, data, {})
            await forecast_service.update_atmosphere(None, fresh, first, due)
            result = await forecast_service.save_result(fresh, first, due, runs.Batches({}))
            assert result["status"] == "live" and fresh.cloud_at == t
            assert fresh.id != first.id and fresh.fetched_at == t
            if t == now:
                assert fresh.stale_sources == ["surface", "air"]
                assert fresh.surface_at == fresh.frames[0].air_at == stamp
                assert fresh.events[0].surface.visibility_m == 1200
                assert fresh.events[0].surface.pm2_5 == 12.3
                assert fresh.events[0].aod == 0.16
                assert forecast_service.cached_result(
                    first.city, fresh, forecast_service.Update(False, True, True), t
                )
            else:
                assert fresh.stale_sources == []
                assert fresh.surface_at is fresh.frames[0].air_at is None
                assert fresh.events[0].surface == weather.surface_at({}, fresh.events[0])
                assert fresh.events[0].aod is None
        first.fetched_at = now
        assert (
            forecast_service.fallback(first.city, first, stamp + timedelta(hours=2))["status"]
            == "unavailable"
        )
        assert (
            first.events[0].surface.visibility_m == 1200 and first.events[0].surface.pm2_5 == 12.3
        )

    asyncio.run(run())


def test_cloud_failure_expires_each_source_and_saves_result(monkeypatch):
    from unittest.mock import AsyncMock

    from app.domain.forecast import Frame, Surface
    from tests.test_api import sample

    async def run():
        await setup()
        now = datetime.now(TZ).replace(hour=14)

        class Clock(datetime):
            @classmethod
            def now(cls, tz=None):
                return now

        monkeypatch.setattr(forecast_service, "datetime", Clock)
        recent = now - timedelta(minutes=20)
        expired = now - timedelta(hours=2)
        due = forecast_service.Update(True, True, True)
        city = "320100"
        prev = forecast_service.prepare_snapshot(city, now, None, due, await sample(), {})
        prev.cloud_at = recent
        prev.reference_runs["CAMS"] = expired
        for e in prev.events:
            e.surface = Surface(visibility_m=100, fog=True, pm2_5=120)
            e.aod = 1.5
            prev.frames.append(Frame(center=prev.grid, size=1, cloud_at=None, air_at=recent))
        monkeypatch.setattr(runs, "current", AsyncMock(return_value=runs.Batches({})))
        monkeypatch.setattr(snapshots, "latest", AsyncMock(return_value=prev))
        monkeypatch.setattr(
            forecast_service, "fetch_weather", AsyncMock(side_effect=httpx.ConnectError("offline"))
        )
        for surface_old, air_old in [(True, False), (False, True), (True, True)]:
            prev.surface_at = expired if surface_old else recent
            for frame in prev.frames:
                frame.air_at = expired if air_old else recent
            result = [item async for item in forecast_service.evaluate(city, None)][-1]
            assert result["status"] == "stale"
            shown = result["snapshot"]
            assert shown.surface_at == (None if surface_old else recent)
            assert all(f.air_at == (None if air_old else recent) for f in shown.frames)
            assert ("CAMS" in shown.reference_runs) == (not air_old)
            assert shown.id != prev.id and shown.cloud_at == recent
            # 20 分钟的空气数据仍有效，近地天气则已到刷新时间。
            assert shown.stale_sources == (["cloud"] if surface_old else ["cloud", "surface"])
            retry = forecast_service.fallback(
                city, shown, now, forecast_service.Update(True, True, air_old)
            )
            assert retry["snapshot"].id == shown.id
            saved = await snapshots.by_id(shown.id)
            assert saved == shown
            for event, old in zip(saved.events, prev.events, strict=True):
                expected = old.model_copy(deep=True)
                if surface_old:
                    expected.surface = Surface(pm2_5=120)
                if air_old:
                    expected.aod = expected.surface.pm2_5 = None
                assert event.surface == expected.surface and event.aod == expected.aod
                assert event.outlooks == expected.outlooks
                assert old.surface.visibility_m == 100 and old.aod == 1.5

    asyncio.run(run())


@pytest.mark.parametrize("status", [503, 200])
def test_new_surface_survives_cloud_failure(monkeypatch, status):
    from unittest.mock import AsyncMock

    from app.domain.forecast import Frame, Snapshot
    from tests.test_api import sample
    from tests.test_shooting import clear_scene

    async def run():
        now = datetime.now(TZ).replace(hour=14, minute=0)
        previous = now - timedelta(minutes=20)

        class Clock(datetime):
            @classmethod
            def now(cls, tz=None):
                return now

        events = [clear_scene(i, p) for i in (0, 1) for p in ("morning", "evening")]
        old = Snapshot(
            city="苏州",
            id="old",
            fetched_at=previous,
            cloud_at=previous,
            surface_at=previous,
            grid=(31.3, 120.6),
            events=events,
            frames=[
                Frame(size=1, center=(31.3, 120.6), cloud_at=None, air_at=previous) for _ in events
            ],
        )
        monkeypatch.setattr(forecast_service, "datetime", Clock)
        monkeypatch.setattr(runs, "current", AsyncMock(return_value=runs.Batches({})))
        monkeypatch.setattr(snapshots, "latest", AsyncMock(return_value=old))
        saved = AsyncMock()
        monkeypatch.setattr(snapshots, "save", saved)
        data = await sample()
        for key, value, unit in [
            ("weather_code", 95, "wmo code"),
            ("visibility", 1800, "m"),
            ("precipitation_probability", 95, "%"),
        ]:
            data["hourly"][key] = [value] * 72
            data["hourly_units"][key] = unit

        async def handler(req):
            if "models" in req.url.params:
                # HTTP 200 但没有逐时云量时，也应独立保留近地天气。
                return httpx.Response(status, json={"latitude": 31, "longitude": 120})
            await asyncio.sleep(0)
            return httpx.Response(200, json=data)

        async with httpx.AsyncClient(transport=httpx.MockTransport(handler)) as client:
            result = [v async for v in forecast_service.evaluate(old.city, client)][-1]
            snap = result["snapshot"]
            assert result["status"] == "stale"
            assert snap.stale_sources == ["cloud"]
            assert snap.surface_at == now and snap.cloud_at == previous
            assert snap.id != old.id and saved.await_args.args[0] == snap
            assert snap.events[1].surface.precipitation_probability == 95
            assert snap.events[1].surface.pm2_5 == 10
            assert snap.events[1].shooting.label == "不宜出发"
            assert old.events[1].shooting.label == "值得期待"
            snapshots.latest.return_value = None
            result = [v async for v in forecast_service.evaluate(old.city, client)][-1]
            assert result["status"] == "unavailable" and not result["snapshot"].id
            assert result["snapshot"].events[1].shooting.label == "不宜出发"

    asyncio.run(run())
