import pytest

from app.agent.readings import ReadingStream, verified

READING = dict(
    cloud_cover_pct=dict(low=0, mid=None, high=90),
    wind_mps=2.3,
    visibility_m=15320,
    sunset="2026-12-31T17:02+08:00",
    aod=0.16,
    glow_index=56,
)


@pytest.mark.parametrize(
    "text",
    [
        "低云量为 **0%**，高云 90％。",
        "低云约占 0%，高云量大概是 90％。",
        "低云占比，约为 0%，高云覆盖率：90%。",
        "风速 2.3 米/秒，能见度 15.3 公里",
        "日落时间 17:02，火烧云指数 56，AOD 为 0.16。",
    ],
)
def test_readings_require_matching_field(text):
    assert verified(text, [READING])
    assert not verified(text, [])


@pytest.mark.parametrize(
    "text",
    [
        "低云约占 **99%**。",
        "低云量大概是 99％",
        "低云占比，约为 99%。",
        "低云量为 90%，高云量 0%。",
        "中云 0%",
        "风速 9 m/s",
        "日落 17:30",
        "能见度 30km",
    ],
)
def test_stream_rejects_wrong_readings_even_across_chunks(text):
    emitted = []
    stream = ReadingStream(emitted.append, {("get_forecast", ""): READING})
    for c in text:
        stream.push(c)
    stream.finish()
    assert stream.invalid
    assert not any(ch.isdigit() for ch in "".join(emitted))


def test_stream_keeps_photography_and_valid_zero():
    out = []
    stream = ReadingStream(out.append, {("get_forecast", ""): READING})
    stream.push("试试 f/8，ISO 100。")
    assert "".join(out) == "试试 f/8，ISO 100。"
    stream.push("低云量 0")
    assert not "".join(out).endswith(" 0")
    stream.push("%。")
    stream.finish()
    assert not stream.invalid and "".join(out).endswith("低云量 0%。")


def test_scale_and_rounded_cloud_percent():
    assert verified("低云较多，可试试 f/8，曝光补偿约为 1 档。", [])
    assert verified("低云量相差 10 个百分点，若高云超过 90% 就再等等。", [])
    assert verified("火烧云指数 0～100 不等于概率。", [])
    assert verified("火烧云指数 0～100 低云 0%", [READING])
    assert verified("低云 23%", [dict(cloud_cover_pct={"low": 22.8})])
    assert not verified("低云 23.0%", [dict(cloud_cover_pct={"low": 22.8})])


def test_compare_across_models_and_cities():
    records = [
        dict(forecast_model="GFS", cloud_cover_pct={"low": 0}),
        dict(forecast_model="ECMWF", cloud_cover_pct={"low": 90}),
    ]
    assert verified("GFS 低云 0%，ECMWF 低云 90%。", records)
    assert not verified("GFS 低云 90%，ECMWF 低云 0%。", records)
    data = dict(
        forecast_model="GFS",
        readings=[
            dict(city="苏州", glow_index=7),
            dict(city="杭州", glow_index=60),
        ],
    )
    stream = ReadingStream(lambda part: None, {("get_nearby_glow", ""): data})
    stream.push("苏州火烧云指数 60，杭州火烧云指数 7。")
    assert stream.invalid


def test_scope_day_period_city_and_model():
    from datetime import datetime, timedelta

    from app.domain.astronomy import TZ

    today = datetime.now(TZ).date()
    tomorrow = today + timedelta(days=1)
    rows = [
        dict(
            day=str(day),
            period=period,
            city=city,
            forecast_model=model,
            cloud_cover_pct={"low": value},
        )
        for day, period, city, model, value in [
            (today, "evening", "苏州", "GFS", 15),
            (tomorrow, "morning", "苏州", "GFS", 10),
            (tomorrow, "evening", "苏州", "GFS", 90),
            (tomorrow, "morning", "苏州", "ECMWF", 80),
            (tomorrow, "morning", "杭州", "GFS", 20),
        ]
    ]
    assert verified("苏州 GFS 明早低云10%，明晚低云90%。", rows)
    assert not verified("苏州 GFS 明早低云90%，明晚低云10%。", rows)
    assert not verified("苏州 GFS 明早低云量将达到 80%。", rows)
    assert not verified(f"{today} 晚霞低云 90%。", rows)
    assert not verified(f"{tomorrow.month}月{tomorrow.day}日早上低云 90%。", rows)
    assert not verified("苏州 GFS 明早低云20%。", rows)
    assert not verified("苏州明早 GFS 低云10%，ECMWF 低云20%。", rows)
    assert verified("苏州明早 GFS 低云10% 而 ECMWF 低云80%。", rows)
    assert not verified("苏州明早 GFS 低云80% 而 ECMWF 低云10%。", rows)
    assert verified("苏州曝光1-2秒，明早 GFS 低云10%。", rows)
    assert verified("今晚 GFS 低云 15%，明晚 低云 90%", rows)
    assert not verified("明天早上低云 90%", rows)
    stream = ReadingStream(
        lambda _: None,
        {
            ("get_nearby_glow", row["period"]): dict(
                day=row["day"],
                period=row["period"],
                forecast_model="GFS",
                readings=[dict(city="苏州", glow_index=row["cloud_cover_pct"]["low"])],
            )
            for row in rows[1:3]
        },
    )
    stream.push("苏州明")
    stream.push("早火烧云指数90。")
    assert stream.invalid


@pytest.mark.parametrize(
    "text",
    [
        "火烧云指数为 99.",
        "日落时间为 17:01.",
        "AOD 为 0.83.",
        "今晚火烧云指数 99%。",
        "火烧云指数 56％。",
        "AOD 为 0.16%。",
        "风速 2.3 公里。",
    ],
)
def test_sentence_periods_and_wrong_units(text):
    assert not verified(text, [])
    assert not verified(text, [READING])
    out = []
    stream = ReadingStream(out.append, {})
    for char in text:
        stream.push(char)
    stream.finish()
    assert stream.invalid and not any(c.isdigit() for c in "".join(out))


def test_period_after_correct_readings():
    text = "日落时间为 17:02. AOD 为 0.16. 火烧云指数为 56."
    assert verified(text, [READING])
    assert not verified(text, [])
    assert not verified("AOD 为 0.83.", [{"aod": 0}])
    assert verified("日落 10 分钟后，用 f/8，ISO 100。", [])
