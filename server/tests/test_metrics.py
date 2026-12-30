import json

from scripts.chat_metrics import distribution, records, summarize

from app.agent.harness import Trace, record_usage


def test_known_cost_on_incomplete_stream():
    trace = Trace(status="cancelled")
    row = dict(model="test", kind="memory")
    record_usage(row, dict(input_tokens=8, output_tokens=2))
    trace.steps = [row, dict(model="test", kind="answer")]
    ok = Trace(status="ok", first_ms=8)
    lines = ["ready", "INFO: chat " + json.dumps(trace.report()), json.dumps(ok.report())]
    stats = summarize(list(records(lines)))
    assert stats["model_calls"] == 2 and stats["unknown_calls"] == 1
    assert stats["known_cny"] == row["cost_nano"] / 1e9
    assert stats["success"]["first_ms"] == dict(n=1, median=8, p95=8)
    assert distribution([None, *range(1, 21)]) == dict(n=20, median=10.5, p95=19)
