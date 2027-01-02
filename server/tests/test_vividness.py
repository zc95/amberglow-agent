"""显色潜力只测试公式性质和数据对齐，不能替代实拍校准。"""

import asyncio
from datetime import datetime

import pytest

from app.domain.astronomy import TZ
from app.domain.forecast import Layers, Surface, weighted_vividness
from app.infrastructure import atlas, weather
from tests.test_api import sample_batch


def score(
    clouds=(100, 100, 100),
    path=(0, 0),
    aod=0.15,
    visibility=20000,
    rain=0,
    fog=False,
    upper_gap=None,
):
    return weighted_vividness(
        [Layers(low=0, mid=0, high=v) for v in clouds],
        path=path,
        upper_gap=upper_gap,
        aod=aod,
        surface=Surface(visibility_m=visibility, fog=fog, precipitation_probability=rain),
    )


def test_persistence_and_obstruction():
    # 缺少高云空隙证据时只给一半持续性奖励。空气条件各贡献四分之一完整度。
    assert score() == score(upper_gap=0) == 1.75
    assert score(upper_gap=1) == 2.5
    assert score((0, 0, 0)) == 0
    assert score((0, 100, 0)) == 0.375
    assert score((50, 50, 50)) > score((0, 100, 0))
    assert score(path=(1, 1)) == pytest.approx(0.25)
    assert score(path=(1, 0)) < score(path=(0, 1)) < score()
    assert score(aod=1.2) < score(aod=0.5) < score()
    assert score(visibility=3000) == score(visibility=3000, fog=True)
    assert score(fog=True) < score(rain=90) < score()
    assert score((100, None, 100)) is None
    assert score(aod=None) == score(visibility=None) == 1 + 0.75 * 0.75
    assert score(path=(None, 0)) == 1 + 0.5 * 0.75
    assert score(path=(None, None)) == 1
    assert score(path=(None, 1)) < 1


def test_regional_inputs_are_local_and_follow_the_sun(monkeypatch):
    async def run():
        city = "320500"
        cells = atlas.grid(city)
        origin = cells[atlas.CENTER]
        east = atlas.path_points(origin, 90)
        west = atlas.path_points(origin, 270)
        assert west[1][1] < west[0][1] < origin[1] < east[0][1] < east[1][1]
        # 将城市对齐格点，确保端到端的两条取数路径可直接对比。
        monkeypatch.setitem(atlas.CITIES, city, origin)

        async def batch(
            client, locations, endpoint, *, surface=False, air_slots=(), cloud_slots=()
        ):
            results = []
            for point in locations:
                _, (row,) = await sample_batch(None, [point], endpoint)
                hourly = row["hourly"]
                row["hourly_units"].update(
                    visibility="m", weather_code="wmo code", precipitation_probability="%"
                )
                hourly["visibility"] = [1500 if point == cells[1] else 20000] * 72
                hourly["weather_code"] = [0] * 72
                hourly["precipitation_probability"] = [0] * 72
                hourly[atlas.AOD] = [1.2 if point == cells[0] else 0.15] * 72
                # 仅东侧的 GFS 低云遮挡，ECMWF 和西侧保持通畅。
                for model in weather.MODELS.values():
                    blocked = point in east and model == "gfs_global"
                    hourly["cloud_cover_low_" + model] = [100 if blocked else 0] * 72
                    hourly["cloud_cover_mid_" + model] = [0] * 72
                    hourly["cloud_cover_high_" + model] = [100] * 72
                results.append(row)
            return datetime.now(TZ), results

        monkeypatch.setattr(atlas, "batch", batch)
        _, (data,) = await batch(None, [origin], weather.ENDPOINT)
        events = weather.events(city, datetime.now(TZ), data)[:2]
        for event in events:
            event.surface = weather.surface_at(data, event)
        events[0].bearing, events[1].bearing = 90, 270
        await atlas.build(None, city, events)
        await atlas.sunward(None, city, events)
        maps = await atlas.regional(None, city, events)
        for e, frame in zip(events, maps, strict=True):
            for name, score_at_city in e.vividness_by_model.items():
                assert frame.glow[name][atlas.CENTER] == score_at_city
            assert frame.glow["ECMWF"][0] < frame.glow["ECMWF"][2]
            assert frame.glow["ECMWF"][1] < frame.glow["ECMWF"][2]
            assert frame.glow["ECMWF"][-1] == pytest.approx(1.75)
        assert events[0].for_model("GFS").vividness_index == pytest.approx(0.25)
        assert events[1].for_model("GFS").vividness_index == 1.75

    asyncio.run(run())


def test_serialization_scores_each_model_once_without_stale_results(monkeypatch):
    from collections import Counter

    from app.domain import forecast
    from app.schemas.forecast import Summary
    from app.services.forecast import cloud_snapshot
    from tests.test_api import sample

    snap = cloud_snapshot("320500", datetime.now(TZ), asyncio.run(sample()))
    summary = Summary(snapshot=snap, status="live")
    expected = [event.outlooks for event in snap.events]
    score = forecast.vividness
    calls = Counter()

    def counted(event, model):
        calls[event.valid_at, model] += 1
        return score(event, model)

    monkeypatch.setattr(forecast, "vividness", counted)
    payload = snap.model_dump(mode="json", exclude_computed_fields=True)
    assert not calls
    first = summary.model_dump(mode="json")["snapshot"]["events"]
    assert calls == {
        (event.valid_at, model): 1 for event in snap.events for model in forecast.MODELS
    }
    for event, outlooks in zip(first, expected, strict=True):
        assert event["outlooks"] == {k: v.model_dump(mode="json") for k, v in outlooks.items()}
        assert "_scores" not in event
    assert snap.model_dump(mode="json", exclude_computed_fields=True) == payload
    assert not any(e._scores is not None for e in snap.events)
    # 同一对象的读数会在合并过程中更新，不能把上次的计算结果带到下次输出。
    snap.events[1].surface.visibility_m = 0
    snap.events[2].trend[2].models["GFS"].low = None
    second = summary.model_dump(mode="json")["snapshot"]["events"]
    assert first[1]["vividness_index"] > 0 and second[1]["vividness_index"] == 0
    assert second[2]["outlooks"]["GFS"]["vividness_index"] is None
    assert second[2]["outlooks"]["ECMWF"]["vividness_index"] is not None
    assert len(calls) == 8 and set(calls.values()) == {2}
