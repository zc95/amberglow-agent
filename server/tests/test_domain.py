from datetime import date, datetime

from app.domain.astronomy import TZ
from app.domain.forecast import Layers, Level, assess, solar_event
from app.infrastructure.weather import events, layers


def test_evidence_limits():
    base = Layers(low=10, mid=60, high=30)
    for low, expected in [
        (10, Level.GOOD),
        (25, Level.GOOD),
        (26, Level.UNKNOWN),
        (None, Level.UNKNOWN),
    ]:
        assert assess({"GFS": base, "ECMWF": base.model_copy(update={"low": low})})[0] == expected
    assert assess({"GFS": base})[2] is None


def test_solar_and_no_weather():
    day = date(2026, 6, 21)
    e = solar_event("320500", day, "evening")
    assert e.solar.hour == 19 and 285 < e.bearing < 305 and e.start < e.solar < e.end
    all_events = events("320500", datetime(2026, 6, 21, tzinfo=TZ), None)
    assert len(all_events) == 4 and all(x.level == Level.UNKNOWN for x in all_events)


def test_unit_and_missing_field():
    slot = datetime(2026, 1, 1, 7, tzinfo=TZ)
    data = {
        "utc_offset_seconds": 28800,
        "hourly": {"time": ["2026-01-01T07:00"], "wind_speed_10m_gfs_global": [20]},
        "hourly_units": {"wind_speed_10m_gfs_global": "km/h"},
    }
    assert layers(data, slot)["GFS"].wind is None


def test_solar_compass_uses_displayed_degrees_after_snapshot_read():
    e = solar_event("320500", date(2026, 12, 24), "evening")
    e.bearing = 243
    payload = e.model_dump(mode="json", exclude_computed_fields=True)
    assert "direction" not in payload
    restored = type(e).model_validate(payload)
    assert restored.direction == restored.model_dump()["direction"] == "西南偏西"
    for degrees, name in {
        0: "北",
        11: "北",
        12: "东北偏北",
        90: "东",
        117: "东南偏东",
        180: "南",
        225: "西南",
        236: "西南",
        237: "西南偏西",
        258: "西南偏西",
        259: "西",
        270: "西",
        296: "西北偏西",
        359: "北",
    }.items():
        assert e.model_copy(update={"bearing": degrees}).direction == name
