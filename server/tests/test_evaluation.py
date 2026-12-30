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
