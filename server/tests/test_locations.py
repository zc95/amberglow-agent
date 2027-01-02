import asyncio
import time
from collections import OrderedDict, deque
from datetime import datetime, timedelta

import httpx
import pytest
from fastapi.testclient import TestClient

from app.domain.astronomy import TZ
from app.domain.places import CITIES, LABELS, city_key
from app.infrastructure import atlas, sky_cache, weather
from app.main import app
from tests.forecast_stream import read_forecast
from tests.test_api import sample, sample_batch, setup


@pytest.fixture
def isolated(monkeypatch):
    monkeypatch.setattr(sky_cache, "_recent", OrderedDict())
    monkeypatch.setattr(sky_cache, "_locks", {})
    monkeypatch.setattr(sky_cache, "_calls", deque())
    monkeypatch.setattr(sky_cache, "_pause", {})


def test_districts_and_aliases(monkeypatch):
    assert len(CITIES) == len(set(LABELS.values())) > 3500
    assert city_key("苏州") == city_key("苏州市") == city_key("320500") == "320500"
    assert city_key("上海") == "310000" and city_key("杭州") == "330100"
    assert all(len(code) == 6 and code.isdigit() for code in CITIES)
    assert LABELS["110105"] == "北京·朝阳区"
    assert LABELS["220104"] == "长春·朝阳区"
    asyncio.run(setup())
    monkeypatch.setattr(atlas, "batch", sample_batch)
    monkeypatch.setattr(weather, "clouds", sample)
    monkeypatch.setattr(weather, "surface", sample)
    with TestClient(app) as c:
        for key in ("朝阳区", "320000", "31.3,120.6"):
            assert c.get(f"/api/forecast/{key}").status_code == 422
        result = read_forecast(c, "/api/forecast/320506")
        assert result["snapshot"]["city"] == "320506"
        assert read_forecast(c, "/api/forecast/吴中区")["status"] == "cache"


def test_shared_points_and_concurrent_queries(isolated, monkeypatch):
    # 单独核算规则网格和边界外方向点的复用。地点补采另测。
    monkeypatch.setattr(atlas, "PLACE_LIMIT", 0)

    async def load():
        requests = []
        _, rows = await sample_batch(None, [(1, 2)], None)

        async def handler(request):
            count = len(request.url.params["latitude"].split(","))
            requests.append(count)
            await asyncio.sleep(0)
            payload = [dict(rows[0], location_id=i) for i in range(count)]
            return httpx.Response(200, json=payload if count > 1 else payload[0])

        async with httpx.AsyncClient(
            transport=httpx.MockTransport(handler), event_hooks={"request": [sky_cache.reserve]}
        ) as client:
            events = weather.events("320500", datetime.now(TZ), await sample())
            await atlas.build(client, "320500", events)
            assert requests == [1] and events[0].aod == 0.16
            await asyncio.gather(
                *(atlas.regional(client, city, events) for city in ("320500", "320506"))
            )
            # 两个相同网格共享云量、近地、空气和边缘光路，已查过的空气点不重复计费。
            cells = atlas.grid("320500")
            halo = {
                p for c in cells for e in events for p in atlas.path_points(c, e.bearing)
            } - set(cells)
            assert sum(requests) == 1 + 49 * 3 + len(halo)
            first = sum(requests)
            await atlas.regional(client, "320509", events)
            # 相邻网格各新增一列地面和空气点，部分云量点已在上一轮光路缓存中。
            assert 14 <= sum(requests) - first < first
            assert sum(c for _, c in sky_cache._calls) == sum(requests)
            for k, (stamp, row) in sky_cache._recent.items():
                sky_cache._recent[k] = (stamp - timedelta(days=1), row)
            refreshed = sum(requests)
            await atlas.regional(client, "320500", events)
            assert sum(requests) - refreshed == first - 1

    asyncio.run(load())


def test_quota_reserves_small_queries_and_obeys_backoff(isolated):
    async def check():
        sky_cache._calls.append((time.monotonic(), 400))
        bulk = httpx.Request("GET", atlas.AIR, params={"latitude": "1,2,3,4,5"})
        with pytest.raises(httpx.RequestError):
            await sky_cache.reserve(bulk)
        single = httpx.Request("GET", atlas.AIR, params={"latitude": "1"})
        await sky_cache.reserve(single)
        await sky_cache.cooldown(
            httpx.Response(429, request=single, headers={"Retry-After": "120"})
        )
        with pytest.raises(httpx.RequestError):
            await sky_cache.reserve(single)
        assert len(sky_cache._calls) == 2

    asyncio.run(check())


def test_places_directory():
    client = TestClient(app)
    response = client.get("/api/areas", headers={"accept-encoding": "gzip"})
    assert response.headers["content-encoding"] == "gzip"
    assert "max-age=86400" in response.headers["cache-control"]
    rows = response.json()
    assert len([p for p in rows if not p["parent"]]) == 34
    assert all("key" not in p for p in rows)
    assert {p["code"]: (p["lat"], p["lon"]) for p in rows if p["selectable"]} == CITIES
    codes = {p["code"] for p in rows}
    assert len(codes) == len(rows)
    assert all(not p["parent"] or p["parent"] in codes for p in rows)
    assert client.get("/api/areas", headers={"accept-encoding": "identity"}).json() == rows
    cached = client.get("/api/areas", headers={"if-none-match": response.headers["etag"]})
    assert cached.status_code == 304 and not cached.content


def test_base_maps_cover_all_locations():
    from app.schemas.places import BaseMap

    client = TestClient(app)
    for x, y in {(int(lon // 5), int(lat // 5)) for lat, lon in CITIES.values()}:
        response = client.get(f"/api/maps/base/{x}/{y}")
        assert response.status_code == 200
        BaseMap.model_validate_json(response.content)


def test_base_map_cache_and_invalid_tiles():
    client = TestClient(app)
    url = "/api/maps/base/24/6"
    response = client.get(url, headers={"accept-encoding": "gzip"})
    assert response.headers["content-encoding"] == "gzip"
    assert "max-age=86400" in response.headers["cache-control"]
    assert client.get(url, headers={"accept-encoding": "identity"}).content == response.content
    cached = client.get(url, headers={"if-none-match": response.headers["etag"]})
    assert cached.status_code == 304 and not cached.content
    assert client.get("/api/maps/base/0/0").status_code == 404
    assert client.get("/api/maps/base/abc/6").status_code == 422
