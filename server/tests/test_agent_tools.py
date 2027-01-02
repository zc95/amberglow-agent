"""工具只读当前快照，允许的地点、执行次数和缓存都限定在本次问答。"""

import asyncio
import json
from datetime import datetime, timedelta
from types import SimpleNamespace
from uuid import uuid4

import pytest

from app.agent.memory import ChatMemory
from app.agent.runner import ModelError, validate_tool_calls
from app.agent.tools import ToolContext, nearby
from app.agent.tools.forecast import VERSION
from app.agent.tools.page import page_action, switch_detail
from app.agent.tools.registry import TOOL_SCHEMAS, execute_tool
from app.domain.astronomy import TZ
from app.domain.forecast import Layers, ShootingAdvice, Surface, display_vividness
from app.schemas.chat import ChatRequest


@pytest.fixture
def scene():
    today = datetime.now(TZ).replace(hour=0, minute=0, second=0, microsecond=0)
    solar = today + timedelta(days=1, hours=7, minutes=10)
    outlook = SimpleNamespace(
        vividness_index=0,
        vividness_short="很低",
        provisional=False,
        shooting=ShootingAdvice(label="谨慎出发", conditions="", summary="可能有雾"),
    )
    event = SimpleNamespace(
        day=solar.date(),
        period="morning",
        end=solar + timedelta(hours=1),
        solar=solar,
        bearing=90,
        light=SimpleNamespace(
            shooting_window=(solar, solar), blue=(solar, solar), golden=(solar, solar)
        ),
        valid_at=solar.replace(minute=0),
        aod=0,
        surface=Surface(visibility_m=5000, fog=True, pm2_5=0, precipitation_probability=0),
        precipitation_end=solar.replace(hour=8, minute=0),
        models={"GFS": Layers(low=0, mid=None, high=60, wind=2)},
        for_model=lambda model: outlook,
        outlooks={"GFS": outlook, "ECMWF": outlook},
        carried_at={"fog": today},
    )
    snap = SimpleNamespace(
        city="320500",
        source_times=lambda: {"surface": today},
        stale_sources=["surface"],
        stale_until=datetime.now(TZ) + timedelta(minutes=5),
        events=[SimpleNamespace(day=today.date(), version=VERSION, period="evening"), event],
    )
    args = dict(day=solar.date().isoformat(), period="morning", forecast_model="GFS")
    body = ChatRequest(snapshot_id=uuid4(), question="明早低云多少？", **args)
    return ToolContext(snap, ChatMemory(body), scene=body), args


def call(ctx, args, name="get_forecast", call_id="a"):
    return asyncio.run(execute_tool(ctx, call_id, name, json.dumps(args)))


def test_forecast_schema_readings_and_reuse(scene):
    ctx, args = scene
    schema = next(
        t["function"]["parameters"] for t in TOOL_SCHEMAS if t["function"]["name"] == "get_forecast"
    )
    assert set(schema["required"]) == set(args) and not schema["additionalProperties"]
    first = call(ctx, args)
    assert first.data["cloud_cover_pct"] == {"low": 0, "mid": None, "high": 60}
    assert first.data["stale_sources"] == ["surface"]
    assert first.data["glow_index"] == first.data["aod"] == 0
    assert first.data["visibility_m"] == 5000 and first.data["wind_mps"] == 2
    assert first.data["fog"] and first.data["shooting"]["label"] == "谨慎出发"
    assert first.data["pm2_5_ug_m3"] == first.data["precipitation_probability_pct"] == 0
    assert first.data["precipitation_type"] is None
    assert first.data["valid_at"].endswith("07:00+08:00")
    assert first.data["sunrise"].endswith("07:10+08:00")
    repeated = call(ctx, dict(reversed(args.items())), call_id="b")
    assert repeated.call_id == "b" and repeated.reused and repeated.data == first.data
    other = call(ctx, {**args, "forecast_model": "ECMWF"}, call_id="c")
    assert not other.reused and other.data["cloud_cover_pct"]["low"] is None


def test_forecast_weather_matches_card_and_checks_numbers():
    from app.agent.readings import verified
    from app.agent.tools.forecast import ForecastArgs, get_forecast
    from app.domain.forecast import Snapshot
    from app.infrastructure.weather import events
    from tests.test_api import sample

    now = datetime.now(TZ)
    snap = Snapshot(
        id=str(uuid4()),
        city="320500",
        grid=(31.3, 120.6),
        fetched_at=now,
        events=events("320500", now, asyncio.run(sample())),
    )
    event = snap.events[2]
    event.surface = Surface(
        precipitation_code=65, precipitation_probability=80, pm2_5=32.3, fog=True
    )
    data = get_forecast(
        snap, ForecastArgs(day=event.day, period=event.period, forecast_model="GFS")
    )
    assert data["shooting"] == event.outlooks["GFS"].shooting.model_dump()
    assert data["shooting"]["label"] == "不宜出发"
    assert data["precipitation_type"] == "大雨" and data["fog"]
    assert verified("降雨概率为 80%，PM2.5 为 32.3 µg/m³", [data])
    assert not verified("降水概率 60%", [data])
    assert not verified("PM2.5 为 35", [data])
    assert not verified("降雨概率 0%", [{"precipitation_probability_pct": None}])


def test_forecast_rejects_invalid_scope_and_expiration(scene):
    ctx, args = scene
    for patch in (
        {"city": "上海"},
        {"period": "night"},
        {"forecast_model": "other"},
        {"day": "2001-01-01"},
    ):
        assert "error" in call(ctx, {**args, **patch}).data
    ctx.snap.events[0].version = "obsolete"
    assert "过期" in call(ctx, args).data["error"]


@pytest.mark.parametrize(
    "name,used",
    [
        ("unknown", set()),
        ("get_nearby_glow", set()),
        ("get_forecast", {"id"}),
        ("get_forecast", {"a", "b", "c", "d"}),
    ],
)
def test_guard_before_dispatch(name, used):
    request = {"name": name, "id": "id", "args": {}}
    with pytest.raises(ModelError):
        validate_tool_calls([request], {"get_forecast"}, used)


def test_nearby_yanan_uses_distance_before_administrative_rank(scene, monkeypatch):
    ctx, args = scene
    ctx.snap.city = "610600"
    monkeypatch.setattr(nearby.settings, "nearby_radius_km", 100)
    candidates = call(ctx, {}, "get_nearby_places").data
    assert candidates["places"] == ["延安·宝塔区", "延安·安塞区", "延安·甘泉县"]
    assert "100 公里内" in nearby.nearby_detail(candidates)
    for name in ("运城", "吕梁"):
        assert "error" in call(ctx, {**args, "places": [name]}, "get_nearby_glow").data


@pytest.mark.parametrize("origin", ["320500", "320506"])
def test_nearby_cities_exclude_home_and_its_districts(scene, monkeypatch, origin):
    ctx, _ = scene
    ctx.snap.city = origin
    monkeypatch.setattr(nearby.settings, "nearby_radius_km", 100)
    cities = call(ctx, {"scope": "cities"}, "get_nearby_places").data
    assert cities["places"] == ["无锡", "嘉兴", "湖州"]
    assert "3 个候选城市" in nearby.nearby_detail(cities)
    districts = call(ctx, {"scope": "districts"}, "get_nearby_places").data
    assert len(districts["places"]) == 3
    assert all(label.startswith("苏州·") for label in districts["places"])
    assert "error" in call(ctx, {"scope": "all"}, "get_nearby_places").data


@pytest.mark.parametrize(
    "origin,radius,expected",
    [("320500", 50, ["无锡"]), ("310115", 100, ["苏州", "嘉兴"]), ("610600", 100, [])],
)
def test_nearby_cities_respect_radius_without_filling_with_districts(
    scene, monkeypatch, origin, radius, expected
):
    ctx, _ = scene
    ctx.snap.city = origin
    monkeypatch.setattr(nearby.settings, "nearby_radius_km", radius)
    assert call(ctx, {"scope": "cities"}, "get_nearby_places").data["places"] == expected


def test_no_candidates_does_not_expand_radius(scene, monkeypatch):
    ctx, _ = scene
    monkeypatch.setattr(nearby.settings, "nearby_radius_km", 1)
    candidates = call(ctx, {"limit": 5}, "get_nearby_places").data
    assert candidates["places"] == [] and not ctx.candidates
    assert "error" in call(ctx, {"radius_km": 300}, "get_nearby_places").data


def test_comparison_merges_cities_and_districts(scene, monkeypatch):
    ctx, args = scene
    monkeypatch.setattr(nearby.settings, "nearby_radius_km", 100)
    monkeypatch.setattr(nearby, "region_frame", lambda *_: object())
    monkeypatch.setattr(
        nearby,
        "place_glow",
        lambda frame, key, *_: dict(city=key, source="地点预报", glow_index=42),
    )
    for scope in ("cities", "districts"):
        names = call(ctx, {"scope": scope}, "get_nearby_places").data["places"]
        result = call(ctx, {**args, "places": names}, "get_nearby_glow").data
        assert len(result["readings"]) == 3
    (card,) = nearby.comparison_cards(ctx)
    assert len({r["key"] for r in card["data"]["readings"]}) == 6


def test_comparison_caps_each_card_after_deduplication(scene):
    ctx, args = scene
    for batch, keys in enumerate((range(5), range(4, 9), range(9, 12))):
        ctx.results[("get_nearby_glow", str(batch))] = {
            **args,
            "readings": [{"key": str(k)} for k in keys],
        }
    cards = nearby.comparison_cards(ctx)
    assert [len(card["data"]["readings"]) for card in cards] == [10, 2]
    assert [r["key"] for card in cards for r in card["data"]["readings"]] == [
        str(k) for k in range(12)
    ]


def test_candidates_and_partial_timeout(scene, monkeypatch):
    ctx, args = scene
    candidates = call(ctx, {}, "get_nearby_places").data
    assert candidates["current_scene"] == args
    names = candidates["places"][:2]
    denied = call(ctx, {**args, "places": ["非候选"]}, "get_nearby_glow")
    assert "error" in denied.data
    monkeypatch.setattr(nearby, "region_frame", lambda *_: object())

    def reading(frame, key, event, model):
        if key == ctx.candidates[names[1]]:
            raise TimeoutError
        return {"city": names[0], "source": "地点预报", "glow_index": 0}

    monkeypatch.setattr(nearby, "place_glow", reading)
    result = call(ctx, {**args, "places": [*names, names[0]]}, "get_nearby_glow").data
    assert result["partial"]
    assert [r["glow_index"] for r in result["readings"]] == [0, None]
    assert result["readings"][1]["source"] == "查询超时"
    assert result["readings"][1]["key"] == ctx.candidates[names[1]]
    # 无效查询不出卡片，重复查询同一地点不会多出一行，另一种模式独立成卡。
    call(ctx, {**args, "places": names[:1]}, "get_nearby_glow")
    call(ctx, {**args, "places": names, "forecast_model": "ECMWF"}, "get_nearby_glow")
    first, second = nearby.comparison_cards(ctx)
    assert first == {
        "type": "nearby_glow",
        "version": 1,
        "data": {**args, "readings": result["readings"]},
    }
    assert second["data"]["forecast_model"] == "ECMWF"


def test_only_one_memory_change_per_question(scene):
    ctx, _ = scene
    ctx.memory = ChatMemory(ctx.scene.model_copy(update={"question": "我常用相机，今天只带手机"}))
    call(ctx, {"profile": {"equipment": "相机"}, "equipment": "手机"}, "edit_memory")
    assert "error" in call(ctx, {"profile": {"equipment": None}}, "edit_memory").data
    assert ctx.memory.profile.equipment == "相机" and ctx.memory.facts.equipment == "手机"


def test_page_switch_only_proposes_one_verified_target(scene):
    ctx, args = scene
    name = "propose_forecast_switch"
    for patch in (
        {"city": "不存在的城市"},
        {"day": "2000-01-01"},
        {"script": "bad"},
        {"forecast_model": "unknown"},
    ):
        assert "error" in call(ctx, {**args, **patch}, name).data
    ambiguous = call(ctx, {**args, "city": "西湖区"}, name).data
    assert "error" in ambiguous and "杭州·西湖区" in ambiguous["options"]
    assert page_action(ctx) is None
    request = {**args, "city": "杭州·西湖区"}
    first = call(ctx, request, name).data
    assert call(ctx, request, name).reused
    action = page_action(ctx)
    assert action["name"] == "switch_forecast" and action["target"] == first["target"]
    assert action["target"]["city"] == "330106" and ctx.snap.city == "320500"
    assert call(ctx, {**args, "city": "杭州"}, name).data["target"]["city"] == "330100"
    assert page_action(ctx) is None


@pytest.mark.parametrize("city", [None, "苏州", "苏州市", "320500"])
def test_current_forecast_needs_no_confirmation(scene, city):
    ctx, args = scene
    result = call(ctx, {**args, "city": city}, "propose_forecast_switch")
    assert "无需切换" in switch_detail(result.data)
    assert "target" not in result.data
    assert page_action(ctx) is None


@pytest.mark.parametrize("change", [{"city": "330100"}, {"period": "evening"}])
def test_single_forecast_change_requires_confirmation(scene, change):
    ctx, args = scene
    call(ctx, {**args, **change}, "propose_forecast_switch")
    assert change.items() <= page_action(ctx)["target"].items()


def test_mode_only_request_does_not_prompt(scene):
    ctx, args = scene
    result = call(ctx, {**args, "forecast_model": "ECMWF"}, "propose_forecast_switch")
    assert "顶部" in switch_detail(result.data)
    assert page_action(ctx) is None


@pytest.mark.parametrize(
    "current,gfs,ecmwf,target",
    [
        ("GFS", 0, 0.5, "ECMWF"),
        ("ECMWF", 0.5, 0, "GFS"),
        ("GFS", 0.5, 0, None),
        ("GFS", 0, 0, None),
        ("GFS", 0, None, None),
        ("GFS", None, 0.5, None),
    ],
)
def test_compare_models_by_current_scene_glow(scene, current, gfs, ecmwf, target):
    ctx, args = scene
    ctx.scene = ctx.scene.model_copy(update={"forecast_model": current})
    event = ctx.snap.events[-1]
    values = {"GFS": gfs, "ECMWF": ecmwf}
    for model, value in values.items():
        event.outlooks[model] = SimpleNamespace(
            **{**vars(event.outlooks[model]), "vividness_index": value}
        )
    call(ctx, {**args, "forecast_model": "ECMWF"})
    assert page_action(ctx) is None
    call(ctx, args)
    action = page_action(ctx)
    if not target:
        assert action is None
        return
    assert action["glow"] == {k: display_vividness(v) for k, v in values.items()}
    assert action["target"] == {
        **args,
        "city": ctx.snap.city,
        "forecast_model": target,
        "end": event.end.isoformat(),
    }
    ctx.scene = ctx.scene.model_copy(update={"period": "evening"})
    assert page_action(ctx) is None
    call(ctx, {**args, "city": "杭州"}, "propose_forecast_switch")
    assert page_action(ctx)["target"]["city"] == "330100"


def test_only_date_changed_requires_confirmation(scene):
    ctx, args = scene
    ctx.scene = ctx.scene.model_copy(update={"day": ctx.scene.day - timedelta(days=1)})
    call(ctx, args, "propose_forecast_switch")
    assert page_action(ctx)["target"]["day"] == args["day"]


def test_memory_requires_current_question_source(scene):
    ctx, _ = scene
    ctx.memory = ChatMemory(ctx.scene.model_copy(update={"question": "我的相机是Ａ７ｍ４"}))
    assert (
        "error"
        in call(ctx, {"profile": {"equipment": "A7M4", "habit": "早起"}}, "edit_memory").data
    )
    assert ctx.memory.profile_patch == {} and not ctx.memory.edited
    assert "error" not in call(ctx, {"profile": {"equipment": "A7 M4"}}, "edit_memory").data
    assert ctx.memory.profile_patch == {"equipment": "A7 M4"}


@pytest.mark.parametrize("fail", [False, True])
def test_preview_upgrade_or_fallback(scene, monkeypatch, fail):
    from app.domain.places import CITIES
    from app.services import region

    ctx, args = scene
    ctx.snap.id = str(uuid4())
    ctx.weather = object()
    names = call(ctx, {}, "get_nearby_places").data["places"]
    base = SimpleNamespace(
        size=2, center=CITIES[ctx.snap.city], location=None, glow={"GFS": [0, 0, 0, 0]}, places={}
    )
    calls = []

    async def regional(*args, preview):
        calls.append(preview)
        if preview:
            return [None, base]
        if fail:
            raise TimeoutError
        places = {key: SimpleNamespace(glow={"GFS": 0.8}) for key in ctx.candidates.values()}
        return [None, SimpleNamespace(places=places)]

    monkeypatch.setattr(region.atlas, "regional", regional)
    monkeypatch.setattr(region, "_regions", region.OrderedDict())
    asyncio.run(region.load_region(ctx.weather, ctx.snap, preview=True))
    result = call(ctx, {**args, "places": names}, "get_nearby_glow").data
    assert calls == [True, False]
    assert result["partial"] is fail
    assert bool(nearby.comparison_cards(ctx)[0]["data"].get("preview")) is fail
    assert all(
        row["source"] == ("地图插值估算" if fail else "地点预报") for row in result["readings"]
    )
    assert all(row["glow_index"] == (0 if fail else 70) for row in result["readings"])


def test_null_only_proposes_deletion(scene):
    ctx, _ = scene
    ctx.memory.profile.equipment = "理光"
    result = call(ctx, {"profile": {"equipment": None}}, "edit_memory")
    assert result.data["pending_forget"] == ["profile.equipment"]
    assert ctx.memory.profile.equipment == "理光"
    assert not ctx.memory.profile_patch and not ctx.memory.reset_history


def test_mixed_forget_and_update_is_not_applied(scene):
    ctx, _ = scene
    ctx.memory.question = "我使用手机"
    result = call(ctx, {"equipment": "手机", "profile": {"habit": None}}, "edit_memory")
    assert "error" in result.data
    assert not ctx.memory.edited and not ctx.memory.profile_patch


@pytest.mark.parametrize("source", ["cloud", "surface", "air"])
def test_stale_deadline_is_enforced_by_chat_and_tools(monkeypatch, source):
    from unittest.mock import AsyncMock

    from fastapi import HTTPException

    from app.agent.tools import forecast
    from app.api.routes import maps
    from app.api.routes.chat import validate_scene
    from app.db import snapshots
    from app.domain.forecast import Frame, Snapshot
    from tests.test_shooting import clear_scene

    now = datetime.now(TZ).replace(hour=14, minute=0)

    class Clock(datetime):
        @classmethod
        def now(cls, tz=None):
            return now

    monkeypatch.setattr(forecast, "datetime", Clock)
    snap = Snapshot(
        city="320500",
        id=str(uuid4()),
        grid=(31.3, 120.6),
        fetched_at=now,
        events=[clear_scene(0), clear_scene(1)],
        frames=[Frame(size=1, center=(31.3, 120.6), air_at=now, cloud_at=None)],
        cloud_at=now,
        surface_at=now,
        stale_sources=[source],
    )
    stamp = now - timedelta(hours=2)
    setattr(snap.frames[0] if source == "air" else snap, source + "_at", stamp)
    body = ChatRequest(
        snapshot_id=snap.id,
        question="低云多少？",
        day=snap.events[1].day,
        period="morning",
        forecast_model="GFS",
    )
    monkeypatch.setattr(snapshots, "by_id", AsyncMock(return_value=snap))
    now -= timedelta(seconds=1)
    assert asyncio.run(validate_scene(body)) is snap
    now += timedelta(seconds=1)
    with pytest.raises(HTTPException) as ex:
        asyncio.run(validate_scene(body))
    assert ex.value.status_code == 404
    with pytest.raises(forecast.SnapshotExpired):
        forecast.select_event(snap, body.day, body.period)
    monkeypatch.setattr(maps, "datetime", Clock)
    with pytest.raises(HTTPException) as unavailable:
        asyncio.run(maps.maps(body.snapshot_id, SimpleNamespace()))
    assert unavailable.value.status_code == 404
    assert snap.model_dump()["stale_until"] == now
    snap.stale_sources = ["cloud", "air", "surface"]
    assert snap.stale_until == now
    snap.stale_sources = []
    assert asyncio.run(validate_scene(body)) is snap
    assert snap.model_dump()["stale_until"] is None
