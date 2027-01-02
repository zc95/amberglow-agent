from datetime import datetime, timedelta

import pytest

from app.domain.astronomy import TZ
from app.domain.forecast import Event, Hour, Layers, Level, Surface, assess, solar_event


def clear_scene(offset=1, period="morning"):
    e = solar_event("320500", datetime.now(TZ).date() + timedelta(days=offset), period)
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
def test_surface_preserves_cloud_assessment(key, value, label, detail):
    e = clear_scene()
    before = e.level, e.score, e.vividness_index
    assert e.shooting.label == "值得期待"
    setattr(e if key == "aod" else e.surface, key, value)
    assert (e.level, e.score) == before[:2]
    if value is None or key == "pm2_5":
        assert e.vividness_index == before[2]
    else:
        assert e.vividness_index < before[2]
    assert e.shooting.label == label
    assert detail in e.shooting.summary


@pytest.mark.parametrize("period", ["morning", "evening"])
def test_card_recalculates_updated_conditions(period):
    e = clear_scene(period=period)
    data = e.model_dump(mode="json", exclude_computed_fields=True)
    assert "shooting" not in data
    data["surface"].update(visibility_m=3000, precipitation_probability=70)
    e = Event.model_validate(data)
    assert e.level == Level.GOOD
    assert e.shooting.label == "谨慎出发"
    assert "3.0 km" in e.shooting.summary and "70%" in e.shooting.summary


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
    assert past.ended


def test_rain_affects_vividness_and_shooting_advice():
    before = clear_scene()
    after = before.model_copy(deep=True)
    after.surface.precipitation_probability = 70
    assert before.level == after.level
    assert after.vividness_index < before.vividness_index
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
    assert e.vividness_index == round(0.54 * (1 - 0.6 * 0.45**2), 3)
    if code == 61:
        e.surface.precipitation_probability = 90
        assert "仍可能见霞" in e.shooting.summary
        assert "大雨" not in e.shooting.summary
        assert e.shooting.label == "谨慎出发"


def test_strong_weather_takes_priority_when_clouds_missing():
    event = clear_scene()
    event.models["GFS"].low = None
    event.level, event.reason, event.score = assess(event.models)
    event.surface.precipitation_code = 95
    assert event.shooting.label == "不宜出发"
    assert "雷暴" in event.shooting.summary
