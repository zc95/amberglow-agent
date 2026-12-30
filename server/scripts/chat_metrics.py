"""从问答回归 JSONL 或服务日志汇总用量，无需读取原始聊天内容。"""

import json
import re
import sys
from collections import Counter
from math import ceil
from statistics import median


def records(lines):
    for line in lines:
        match = re.search(r"(?:^|\bchat\s+)(\{.*\})\s*$", line)
        if not match:
            continue
        try:
            entry = json.loads(match[1])
        except ValueError:
            continue
        if (
            isinstance(entry, dict)
            and {"request_id", "status", "calls", "steps", "cost_nano"} <= entry.keys()
        ):
            yield entry


def distribution(values):
    numbers = sorted(v for v in values if v is not None)
    if not numbers:
        return None
    return dict(n=len(numbers), median=median(numbers), p95=numbers[ceil(len(numbers) * 0.95) - 1])


def summarize(rows):
    ok = [r for r in rows if r["status"] == "ok"]
    # 失败和取消也可能已计费。汇总已知的单次模型调用，标记缺失量。
    calls = [s for r in rows for s in r["steps"] if "model" in s]
    known = [s for s in calls if "cost_nano" in s]
    tests = [r for r in rows if "issues" in r]
    return dict(
        requests=len(rows),
        statuses=Counter(r["status"] for r in rows),
        passed=sum(not r["issues"] and r["status"] == "ok" for r in tests),
        cases=len(tests),
        failures=[(r["case"], r["issues"]) for r in tests if r["issues"]],
        success={
            key: distribution(r[key] for r in ok)
            for key in ("first_ms", "total_ms", "calls", "tokens", "cost_nano")
        },
        model_calls=len(calls),
        memory_calls=sum(s["kind"] == "memory" for s in calls),
        unknown_calls=len(calls) - len(known),
        input_tokens=sum(s["input"] for s in known),
        cached_tokens=sum(s["cached"] for s in known),
        output_tokens=sum(s["output"] for s in known),
        known_cny=sum(s["cost_nano"] for s in known) / 1_000_000_000,
    )


if __name__ == "__main__":
    rows = list(records(sys.stdin))
    if not rows:
        raise SystemExit("没有可统计的请求记录")
    print(json.dumps(summarize(rows), indent=2))
