from datetime import UTC, date

import pytest
from astral import Observer
from astral.sun import elevation

from app.domain.forecast import solar_event
from app.domain.places import CITIES


@pytest.mark.parametrize("city", ["320500", "232701", min(CITIES, key=lambda k: CITIES[k][1])])
@pytest.mark.parametrize("day", [date(2026, 12, 25), date(2026, 6, 21)])
@pytest.mark.parametrize("period", ["morning", "evening"])
def test_light(city, day, period):
    e = solar_event(city, day, period)
    light = e.light
    assert light.golden[0] < e.solar < light.golden[1]
    assert light.blue[0] < light.blue[1]
    if period == "morning":
        assert light.blue[1] == light.golden[0]
    else:
        assert light.golden[1] == light.blue[0]
    assert e.start < e.solar < e.end
    for window, expected in [
        (light.blue, [-6, -4]),
        (light.golden, [-4, 6]),
        ((e.start, e.end), [-6, 2]),
    ]:
        angles = sorted(
            elevation(Observer(*CITIES[city]), t.astimezone(UTC), False) for t in window
        )
        assert angles == pytest.approx(expected, abs=0.01)
    for t in [light.moonrise, light.moonset]:
        assert t is None or t.date() == day


def test_moon_error_does_not_break_forecast(monkeypatch):
    from astral import moon

    from app.domain.astronomy import photo_light

    def invalid_time(*args):
        raise ValueError("hour must be in 0..23")

    monkeypatch.setattr(moon, "riseset", invalid_time)
    e = solar_event("310000", date(2027, 1, 3), "evening")
    result = photo_light.__wrapped__(e.city, e.day, e.period, e.solar)
    assert not result.moon_times_available and result.blue[0] > e.solar
