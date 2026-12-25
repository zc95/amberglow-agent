import asyncio
import json
from datetime import datetime, timedelta
from types import SimpleNamespace
from uuid import uuid4

import pytest
from fastapi.testclient import TestClient
from pydantic import SecretStr

from app.agent import model_planner, planner
from app.agent.graph import graph
from app.agent.memory import Turn
from app.agent.tools import executor
from app.domain.astronomy import TZ
from app.domain.forecast import Layers, assess, solar_event
from app.main import app

QUESTION = "明日朝霞你这个暂时无法判断是啥意思"


def shanghai():
    e = solar_event("上海", datetime.now(TZ).date() + timedelta(days=1), "morning")
    e.models = {
        "GFS": Layers(low=100, mid=0, high=5, wind=4.9),
        "ECMWF": Layers(low=43, mid=30, high=10, wind=4.3),
    }
    e.level, e.reason, e.score = assess(e.models)
    return e


def ask(e, q, history=None):
    result = asyncio.run(graph.ainvoke({"event": e, "question": q, "history": history or []}))
    return "".join(result["answers"])


def test_explain_actual_disagreement(monkeypatch):
    monkeypatch.setattr(model_planner.settings, "deepseek_api_key", SecretStr("no-live-model"))
    monkeypatch.setattr(model_planner, "ChatDeepSeek", lambda **kw: pytest.fail("无需模型"))
    e = shanghai()
    answer = ask(e, QUESTION)
    assert all(
        f in answer for f in ("上海", "朝霞", "100%", "43%", "57 个百分点", "15 个百分点", "日出")
    )
    assert "日落" not in answer
    history = [Turn(question=QUESTION, answer=answer)]
    assert "专程" in ask(e, "那值得早起吗？", history)
    assert "不能认定" in ask(e, "那哪个更准？", history)
    high = ask(e, "那高云呢？", history)
    assert "5%" in high and "10%" in high and "57 个百分点" not in high


def test_missing_is_different():
    e = shanghai()
    e.models["ECMWF"].high = None
    e.level, e.reason, e.score = assess(e.models)
    answer = ask(e, QUESTION)
    assert "缺少ECMWF 的高云量" in answer and "阈值" not in answer
    assert "换地点" in ask(e, "苏州明天如何")
    assert "只覆盖" in ask(e, "明日晚霞呢")


def test_history_is_scoped_and_sent_as_data(monkeypatch):
    e = shanghai()
    ref = {"snapshot_id": str(uuid4()), "day": e.day.isoformat(), "period": "morning"}

    async def resolve(_):
        return e, [e]

    monkeypatch.setattr("app.api.routes.analysis.resolve", resolve)
    captured = []

    class Planner:
        def __init__(self, **kwargs):
            pass

        async def ainvoke(self, messages, **kwargs):
            captured.append(json.loads(messages[-1][1]))
            return SimpleNamespace(
                content='{"actions":["forecast"],"focus":"high"}',
                usage_metadata={"total_tokens": 345},
            )

    monkeypatch.setattr(model_planner, "ChatDeepSeek", Planner)
    monkeypatch.setattr(model_planner.settings, "deepseek_api_key", SecretStr("no-live-model"))
    matching = {**ref, "question": "高云多吗", "answer": "历史中有错误的 88%"}
    history = [
        matching,
        {**matching, "period": "evening"},
        {**matching, "snapshot_id": str(uuid4())},
    ]
    with TestClient(app) as client:
        body = {**ref, "question": "这一层呢？", "history": history}
        resp = client.post("/api/analysis", json=body)
        assert json.loads(resp.text.strip().splitlines()[-1][6:])["tokens"] == 345
        assert "5%" in resp.text and "10%" in resp.text and "88%" not in resp.text
        assert captured[0]["最近问答"] == [
            {"question": matching["question"], "answer": matching["answer"]}
        ]
        assert captured[0]["本场报告"]["models"]["GFS"]["low"] == 100
        assert (
            client.post("/api/analysis", json={**body, "history": history + [matching]}).status_code
            == 422
        )


def test_retrieval_conditioned_generation_and_fallback(monkeypatch):
    e = shanghai()
    e.aod = 0.33

    class Model:
        explanation = "气溶胶对霞光的影响还取决于光路和观察方向。"

        def __init__(self, **kwargs):
            pass

        async def ainvoke(self, messages, **kwargs):
            evidence = json.loads(messages[0][1].split("检索资料")[-1])
            assert len(evidence) <= 3
            assert any(c["id"] == "WX-18" and c["limit"] and c["answer"] for c in evidence)
            assert json.loads(messages[1][1])["本场报告"]["aod"] == 0.33
            result = {"actions": ["knowledge"], "card": "WX-18", "explanation": self.explanation}
            return SimpleNamespace(content=json.dumps(result), usage_metadata={})

    monkeypatch.setattr(model_planner.settings, "deepseek_api_key", SecretStr("no-live-model"))
    monkeypatch.setattr(model_planner, "ChatDeepSeek", Model)
    question = "AOD 会影响霞光吗？"
    reply = ask(e, question)
    assert "0.33" in reply and Model.explanation in reply
    Model.explanation = "保证有99%概率看到霞光"
    reply = ask(e, question)
    assert "99%" not in reply and "晴空曙暮光" in reply


def test_trace_follows_actual_actions(monkeypatch):
    e = shanghai()

    async def resolve(_):
        return e, [e]

    class FailedPlanner:
        def __init__(self, **kwargs):
            pass

        async def ainvoke(self, *args, **kwargs):
            raise TimeoutError()

    monkeypatch.setattr("app.api.routes.analysis.resolve", resolve)
    monkeypatch.setattr(model_planner.settings, "deepseek_api_key", SecretStr("no-live-model"))
    monkeypatch.setattr(model_planner, "ChatDeepSeek", FailedPlanner)
    with TestClient(app) as client:

        def records(q):
            response = client.post(
                "/api/analysis",
                json={
                    "snapshot_id": str(uuid4()),
                    "day": e.day.isoformat(),
                    "period": e.period,
                    "question": q,
                },
            )
            items = [
                json.loads(line[6:])
                for line in response.text.splitlines()
                if line.startswith("data: ")
            ]
            final = items[-1]
            assert final["trace"] == [
                {k: v for k, v in row.items() if k != "id"} for row in items[:-1]
            ]
            assert final["elapsed_ms"] >= final["trace"][-1]["ms"]
            return final

        local = records("光板天吗")
        assert "光板天" in local["answer"][0] and "100%" in local["answer"][0]
        assert all("DeepSeek" not in row["step"] for row in local["trace"])
        assert "检索摄影气象知识" not in [row["step"] for row in local["trace"]]
        fallback = records("AOD 会影响霞光吗？")
        assert "检索摄影气象知识" in [row["step"] for row in fallback["trace"]]
        assert any("DeepSeek" in row["step"] for row in fallback["trace"])
        assert any(row["warning"] and "本地规则" in row["step"] for row in fallback["trace"])
        assert fallback["trace"][-1]["step"] == "整理回答"
        assert [row["method"] for row in local["trace"]] == ["snapshot", "scene", "tool", "graph"]
        retrieval = ["snapshot", "scene", "hybrid", "rerank", "relevance", "planner"]
        assert [row["method"] for row in fallback["trace"]] == [
            *retrieval,
            "fallback",
            "extract",
            "graph",
        ]

        class Planner(FailedPlanner):
            card = "WX-18"
            explanation = "气溶胶对霞光的影响还取决于观察方向。"

            async def ainvoke(self, *args, **kwargs):
                plan = {
                    "actions": ["knowledge"],
                    "card": self.card,
                    "explanation": self.explanation,
                }
                return SimpleNamespace(
                    content=json.dumps(plan), usage_metadata={"total_tokens": 155}
                )

        monkeypatch.setattr(model_planner, "ChatDeepSeek", Planner)
        generated = records("AOD 会影响霞光吗？")
        assert generated["tokens"] == 155
        assert [row["method"] for row in generated["trace"]] == [
            *retrieval,
            "schema",
            "rag",
            "graph",
        ]
        assert generated["trace"][-2]["detail"] == generated["card"]["id"] == "WX-18"
        Planner.explanation = "保证有99%概率看到霞光"
        assert records("AOD 会影响霞光吗？")["trace"][-2]["method"] == "extract"
        Planner.card = "WX-999"
        assert records("AOD 会影响霞光吗？")["trace"][-2]["method"] == "no_evidence"


def test_no_evidence_cannot_cite_model_invented_card(monkeypatch):
    class Model:
        def __init__(self, **kwargs):
            pass

        async def ainvoke(self, messages, **kwargs):
            assert json.loads(messages[0][1].split("检索资料")[-1]) == []
            result = {"actions": ["knowledge"], "card": "WX-05", "explanation": "虚构解释"}
            return SimpleNamespace(content=json.dumps(result), usage_metadata={})

    monkeypatch.setattr(model_planner.settings, "deepseek_api_key", SecretStr("no-live-model"))
    monkeypatch.setattr(model_planner, "ChatDeepSeek", Model)
    output = asyncio.run(graph.ainvoke({"event": shanghai(), "question": "云服务器每个月多少钱"}))
    assert output["card"] is None and output["explanation"] is None
    assert "没有找到足够相关" in output["answers"][0]


def test_retrieval_context_only_for_ellipsis(monkeypatch):
    queries = []

    async def capture(question, writer):
        queries.append(question)
        return []

    monkeypatch.setattr(planner, "retrieve", capture)
    past = [Turn(question="什么是气溶胶", answer="历史回答不能视作证据")]
    for q in ("那它会影响颜色吗", "为什么太阳下山后还有晚霞"):
        asyncio.run(planner.decide({"event": shanghai(), "history": past, "question": q}))
    assert queries == ["什么是气溶胶 追问：那它会影响颜色吗", "为什么太阳下山后还有晚霞"]


@pytest.mark.parametrize("selection", [None, "WX-999"])
def test_planner_can_decline_retrieved_evidence(monkeypatch, selection):
    class Model:
        def __init__(self, **kwargs):
            pass

        async def ainvoke(self, messages, **kwargs):
            assert json.loads(messages[0][1].split("检索资料")[-1])
            result = {"actions": ["knowledge"], "card": selection, "explanation": "未核实的内容"}
            return SimpleNamespace(content=json.dumps(result), usage_metadata={})

    monkeypatch.setattr(model_planner.settings, "deepseek_api_key", SecretStr("no-live-model"))
    monkeypatch.setattr(model_planner, "ChatDeepSeek", Model)
    monkeypatch.setattr(planner, "rules", lambda _: pytest.fail("有效模型计划无需降级"))
    output = asyncio.run(graph.ainvoke({"event": shanghai(), "question": "AOD 是什么"}))
    assert output["mode"] == "DeepSeek"
    assert output["card"] is None and output["explanation"] is None
    assert "没有找到足够相关" in output["answers"][0]


def test_ended_scene_preserves_chat_without_live_direction(monkeypatch):
    past = solar_event("苏州", datetime.now(TZ).date() - timedelta(days=1), "evening")
    past.models = shanghai().models
    past.level, past.reason, past.score = assess(past.models)

    async def resolve(_):
        return past, [past]

    monkeypatch.setattr("app.api.routes.analysis.resolve", resolve)
    monkeypatch.setattr(
        executor, "directional", lambda *_: pytest.fail("已结束的场次不能补查最新云量")
    )
    body = {"snapshot_id": str(uuid4()), "day": past.day.isoformat(), "period": "evening"}
    with TestClient(app) as client:

        def ask_past(q):
            response = client.post("/api/analysis", json={**body, "question": q})
            assert response.status_code == 200
            final = json.loads(response.text.strip().splitlines()[-1][6:])
            assert final["trace"][0]["step"] == "回看本场预报"
            return final

        result = ask_past("值得去吗？")
        answer = "".join(result["answer"])
        assert "57 个百分点" in answer and "无法确认现场" in answer and "出发前" not in answer
        result = ask_past("太阳方向有遮挡吗？")
        assert "补查太阳方向云层" not in result["steps"]
        assert past.direction in "".join(result["answer"])
        assert ask_past("AOD 是什么？")["card"]["id"] == "WX-05"


def test_local_light_times(monkeypatch):
    monkeypatch.setattr(model_planner.settings, "deepseek_api_key", SecretStr("no-live-model"))
    monkeypatch.setattr(model_planner, "ChatDeepSeek", lambda **kw: pytest.fail("无需模型"))
    e = shanghai()
    answer = ask(e, "明早蓝调几点开始？")
    assert e.light.blue[0].strftime("%H:%M") in answer
    assert e.light.golden[1].strftime("%H:%M") in answer
