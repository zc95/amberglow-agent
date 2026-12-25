import asyncio
from datetime import datetime, timedelta

import pytest

from app.agent import planner
from app.agent.graph import graph
from app.agent.tools.forecast import outlook
from app.domain.astronomy import TZ
from app.domain.forecast import Event, Hour, Layers, Level, Surface, assess, solar_event


def clear_scene(offset=1, period="morning"):
    e = solar_event("苏州", datetime.now(TZ).date() + timedelta(days=offset), period)
    e.models = {name: Layers(low=10, mid=60, high=50) for name in ("GFS", "ECMWF")}
    e.level, e.reason, e.score = assess(e.models)
    e.trend = [Hour(time=e.valid_at + timedelta(hours=i), models=e.models) for i in range(-2, 3)]
    e.surface = Surface(visibility_m=15000, fog=False, precipitation_probability=0, pm2_5=10)
    e.aod = 0.13
    return e


@pytest.mark.parametrize(
    "key, value, label, detail",
    [
        ("visibility_m", 10000, "值得期待", ""),
        ("visibility_m", 5000, "可以关注", "5.0 km"),
        ("visibility_m", 800, "谨慎出发", "800 m"),
        ("fog", True, "谨慎出发", "预计有雾"),
        ("precipitation_probability", 40, "可以关注", "40%"),
        ("precipitation_probability", 60, "谨慎出发", "60%"),
        ("pm2_5", 75, "可以关注", "PM2.5"),
        ("aod", 0.5, "可以关注", "AOD"),
        ("fog", None, "可以关注", "近地预报不全"),
        ("visibility_m", None, "可以关注", "近地预报不全"),
        ("precipitation_probability", None, "可以关注", "近地预报不全"),
    ],
)
def test_only_shooting_changes(key, value, label, detail):
    e = clear_scene()
    before = e.level, e.score, e.vividness_index
    assert e.shooting.label == "值得期待"
    setattr(e if key == "aod" else e.surface, key, value)
    assert (e.level, e.score, e.vividness_index) == before
    assert e.shooting.label == label
    assert detail in e.shooting.summary


@pytest.mark.parametrize("period", ["morning", "evening"])
def test_card_and_assistant_agree_on_updated_conditions(period, monkeypatch):
    e = clear_scene(period=period)
    # 旧快照即使含有序列化后的建议，也必须按本次近地读数重新派生。
    data = e.model_dump(mode="json")
    data["surface"].update(visibility_m=3000, precipitation_probability=70)
    e = Event.model_validate(data)
    assert e.level == Level.GOOD
    assert e.shooting.label == "谨慎出发"
    assert "3.0 km" in e.shooting.summary and "70%" in e.shooting.summary
    assert e.shooting.summary in outlook(e)
    monkeypatch.setattr(planner, "retrieve", lambda *_: pytest.fail("本场数据无需再检索"))
    for q in ("值得去吗？", "为什么谨慎出发？", "能见度这么低，还值得出发吗？"):
        result = asyncio.run(graph.ainvoke({"event": e, "question": q}))
        assert e.shooting.label in result["answers"][0]
        assert e.shooting.summary in result["answers"][0]
        assert result["tokens"] == 0


@pytest.mark.parametrize("low, upper, index", [(95, 50, 0.025), (10, 0, 0.0)])
def test_faint_color_prioritizes_outlook_over_surface_details(low, upper, index):
    e = clear_scene()
    for m in e.models.values():
        m.low, m.mid, m.high = low, upper, upper
    e.level, e.reason, e.score = assess(e.models)
    assert e.vividness_index == index
    expected = "预计难见明显霞色，不建议专程前往。"
    assert e.shooting.summary == expected

    data = e.model_dump(mode="json")
    data["reason"] = "低云覆盖较多，可能遮住霞光。"
    data["surface"].update(visibility_m=4900, precipitation_probability=76, precipitation_code=51)
    e = Event.model_validate(data)
    assert e.shooting.label == "条件不佳"
    assert e.shooting.summary == expected
    assert expected in outlook(e)
    assert "4.9 km" in e.shooting.conditions and "76%" in e.shooting.conditions
    e.surface.precipitation_code = 95
    assert e.shooting.label == "不宜出发"
    assert "雷暴" in e.shooting.summary


def test_faint_color_requires_complete_trend_and_consistent_forecasts():
    e = clear_scene()
    for m in e.models.values():
        m.low, m.mid, m.high = 90, 50, 50
    e.level, e.reason, e.score = assess(e.models)
    assert e.vividness_index == 0.05
    assert e.shooting.summary == e.reason

    e.models["ECMWF"].low = 100
    e.models["GFS"].low = 84
    e.level, e.reason, e.score = assess(e.models)
    assert e.for_model("ECMWF").vividness_index == 0
    assert e.for_model("GFS").vividness_index == 0.08
    assert e.shooting.label == "预报分歧"
    assert "分歧" in e.shooting.summary and "显色潜力偏低" in e.shooting.summary

    e.models["GFS"].low = 100
    e.level, e.reason, e.score = assess(e.models)
    e.trend = []
    assert e.vividness_index is None
    assert e.shooting.summary == e.reason


def test_priority_and_ended():
    e = clear_scene()
    e.surface.fog = True
    for low, expected in [(90, "条件不佳"), (None, "资料不足"), (70, "预报分歧")]:
        e.models["ECMWF"].low = low
        e.models["GFS"].low = 10 if low == 70 else low
        e.level, e.reason, e.score = assess(e.models)
        assert e.shooting.label == expected
        assert "预计有雾" in e.shooting.summary
    past = clear_scene(offset=-1)
    past.surface.fog = True
    text = outlook(past)
    assert "预计有雾" in text and "已结束" in text and "出发" not in text


def test_surface_change_only_affects_shooting_advice():
    before = clear_scene()
    after = before.model_copy(deep=True)
    after.surface.precipitation_probability = 70
    assert before.level == after.level
    assert before.shooting.label == "值得期待"
    assert after.shooting.label == "谨慎出发"
    assert "降水概率 70%" in after.shooting.summary


@pytest.mark.parametrize(
    "code, name, label",
    [
        (61, "小雨", "可以关注"),
        (63, "中雨", "谨慎出发"),
        (65, "大雨", "不宜出发"),
        (80, "小阵雨", "可以关注"),
        (82, "强阵雨", "不宜出发"),
        (95, "雷暴", "不宜出发"),
    ],
)
def test_precipitation_type_is_independent_of_probability(code, name, label):
    e = clear_scene()
    e.surface.precipitation_probability = 45
    e.surface.precipitation_code = code
    assert e.shooting.label == label
    assert name in e.shooting.summary
    assert e.model_dump(mode="json")["surface"]["precipitation_type"] == name
    assert e.vividness_index == 0.54
    if code == 61:
        e.surface.precipitation_probability = 90
        assert "仍可能见霞" in e.shooting.summary
        assert "大雨" not in e.shooting.summary
        assert e.shooting.label == "谨慎出发"
    elif code == 65:
        assert "不建议专程" in outlook(e)
