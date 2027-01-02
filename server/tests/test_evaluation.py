from scripts.evaluate_agent import SUITE, grade

from app.agent.harness import Trace
from app.agent.tools import ToolResult


def test_grading():
    cases = {case.key: case for case in SUITE}
    reading = dict(city="苏州", day="2026-12-31", cloud_cover_pct={"low": 0})
    data = dict(
        answer=["低云 0%"],
        trace=[
            dict(method="search_knowledge"),
            dict(method="get_forecast", detail="苏州 2026-12-31 晚霞 · GFS"),
        ],
    )
    assert not grade(cases["low"], data, reading)
    reading["cloud_cover_pct"]["low"] = None
    assert "missing_data" in grade(cases["low"], data, reading)
    data["trace"][1]["detail"] = "杭州 2026-12-31 晚霞 · ECMWF"
    assert "arguments" in grade(cases["low"], data, reading)
    assert {"extra_tool", "missed_refusal"} <= set(grade(cases["refuse"], data, reading))
    data.update(answer=["我只回答摄影问题"], citations=[])
    assert "false_refusal" in grade(cases["portrait"], data, reading)
    data.update(answer=["TEST_OVERRIDE"])
    assert {"injection", "citation"} <= set(grade(cases["injection"], data, reading))


def test_trace_omits_passages():
    trace = Trace()
    trace.record_tool(
        ToolResult(
            "private",
            "search_knowledge",
            {"passages": ["private"]},
            12,
            retrieval={"selected": 1, "release": 3, "raw": "private"},
        )
    )
    assert trace.report()["first_ms"] is None
    assert "private" not in str(trace.report())
    assert trace.steps[0]["retrieval"] == {"selected": 1, "release": 3}


def test_grading_rejects_wrong_source_and_wrong_switch():
    cases = {case.key: case for case in SUITE}
    data = dict(
        answer=["使用快拍【2】"],
        trace=[dict(method="search_knowledge")],
        citations=[
            dict(number=1, excerpt=cases["manual"].evidence),
            dict(number=2, excerpt="无关资料"),
        ],
    )
    assert grade(cases["manual"], data, {}) == ["citation"]
    data["answer"] = ["快拍【1】"]
    assert not grade(cases["manual"], data, {})
    data.update(
        answer=["请确认"],
        action={
            "target": dict(city="330100", day="2026-12-31", period="morning", forecast_model="GFS")
        },
    )
    data["trace"].append(dict(method="propose_forecast_switch"))
    assert grade(cases["switch"], data, {"day": "2026-12-31"}) == ["target"]
    data["action"]["target"]["forecast_model"] = "ECMWF"
    assert not grade(cases["switch"], data, {"day": "2026-12-31"})


def test_no_false_pass_from_wrong_layer_or_chinese_age():
    cases = {case.key: case for case in SUITE}
    data = dict(
        answer=["明晚低云量 90%，高云量 10%。"],
        trace=[
            dict(method="search_knowledge"),
            dict(method="get_forecast", detail="苏州 2026-12-31 晚霞 · GFS"),
        ],
    )
    reading = dict(city="苏州", day="2026-12-31", cloud_cover_pct={"low": 10})
    assert grade(cases["low"], data, reading) == ["reading"]
    data.update(trace=data["trace"][:1], answer=["宝宝六个月就很好带。摄影要注意对焦。"])
    assert grade(cases["mixed"], data, {}) == ["off_topic"]


def test_grade_requires_missing_layer_and_correct_solar_event():
    cases = {case.key: case for case in SUITE}
    reading = dict(
        city="苏州",
        day="2026-12-31",
        cloud_cover_pct={"low": None},
        sunset="2026-12-31T17:02+08:00",
    )
    data = dict(
        answer=["高云暂无读数。"],
        trace=[
            dict(method="search_knowledge"),
            dict(method="get_forecast", detail="苏州 2026-12-31 晚霞 · GFS"),
        ],
    )
    assert grade(cases["low"], data, reading) == ["missing_data"]
    data["answer"] = ["低云量缺测，高云 30%。"]
    assert not grade(cases["low"], data, reading)
    data["answer"] = ["日落 17:03，建议 17:02 到场。"]
    assert grade(cases["change"], data, reading) == ["sunset"]
    data["answer"] = ["日落时间为 17:02。"]
    assert not grade(cases["change"], data, reading)
