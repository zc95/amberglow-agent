import asyncio
import json
from datetime import datetime, timedelta
from types import SimpleNamespace

import pytest
from fastapi.testclient import TestClient
from pydantic import SecretStr

from app.agent import model_planner, planner
from app.agent.graph import graph
from app.agent.memory import (
    ANSWER_LIMIT,
    QUESTION_LIMIT,
    Turn,
    select_scene,
    short_answers,
)
from app.domain.astronomy import TZ
from app.infrastructure import atlas, weather
from app.main import app
from tests.test_api import sample, sample_batch, setup


def test_same_snapshot_across_periods_and_days(monkeypatch):
    asyncio.run(setup())
    monkeypatch.setattr(model_planner.settings, "deepseek_api_key", SecretStr("test-only"))
    monkeypatch.setattr(
        model_planner, "ChatDeepSeek", lambda **kw: pytest.fail("简单预报问题无需模型")
    )
    monkeypatch.setattr(atlas, "batch", sample_batch)
    monkeypatch.setattr(weather, "request", sample)
    with TestClient(app) as client:
        snap = client.get("/api/forecast/330106").json()["snapshot"]
        morning, evening, later = (snap["events"][n] for n in (2, 3, 5))
        ref = {"snapshot_id": snap["id"], "period": "morning", "day": morning["day"]}
        history = []

        def ask(q):
            resp = client.post(
                "/api/analysis", json={**ref, "question": q, "history": history[-3:]}
            )
            assert resp.status_code == 200
            last = json.loads(resp.text.strip().splitlines()[-1][6:])
            text = "\n".join(last["answer"])
            assert 0 < len(text) <= ANSWER_LIMIT
            assert last["tokens"] is None
            history.append({**ref, "topic": last["topic"], "question": q, "answer": text})
            return text, last

        for q in ("杭州的晚霞质量如何", "晚霞质量如何"):
            text, out = ask(q)
            assert "晚霞" in text and "朝霞" not in text and "换地点" not in text
            assert evening["start"][11:16] in text and "火烧云鲜艳度" in text
            assert "晚霞" in out["trace"][0]["detail"]
            assert out["topic"] == {"day": evening["day"], "period": "evening"}
        text, _ = ask("那几点拍？")
        assert evening["solar"][11:16] in text and "落下" in text
        text, out = ask("后天呢")
        assert out["topic"] == {"day": later["day"], "period": "evening"}
        text, out = ask("那明早呢")
        assert out["topic"] == {"day": morning["day"], "period": "morning"}
        assert "只覆盖" in ask("大后天的晚霞如何")[0]
        assert "换地点" in ask("北京晚霞质量如何")[0]
        assert (
            client.post(
                "/api/analysis", json={**ref, "question": "云" * (QUESTION_LIMIT + 1)}
            ).status_code
            == 422
        )


def test_date_and_period_resolution():
    now = datetime.now(TZ)
    events = weather.events("杭州", now, None)
    selected = events[2]
    target = events[5]
    day = now.date() + timedelta(days=2)
    for question in (
        "后天的日落",
        f"{day.month}月{day.day}日傍晚",
        f"{day.day}号晚霞",
        f"{day}晚霞",
    ):
        assert select_scene(selected, events, question, []) == (target, "")
    assert select_scene(selected, events, "PM2.5 多少", []) == (selected, "")
    assert select_scene(selected, events, "24-70mm，快门 1/30 秒够吗", []) == (selected, "")
    assert select_scene(selected, events, "后天日落用 1/60s 合适吗", []) == (target, "")
    assert select_scene(selected, events, "朝霞和晚霞有什么区别", []) == (selected, "")
    assert select_scene(selected, events, "今天和明天", [])[1]
    assert (
        select_scene(selected, events, "那几点拍", [Turn(question="晚霞呢", answer="无关内容")])[0]
        == events[3]
    )


def test_answer_budget():
    assert short_answers(["云" * 179 + "。", "不能再加。"]) == ["云" * 179 + "。"]
    clipped = short_answers(["云" * 159 + "。", "还有十分钟。" + "下" * 50 + "。"])
    assert clipped[-1] == "还有十分钟。"
    assert len("\n".join(clipped)) <= ANSWER_LIMIT


def test_model_budget(monkeypatch):
    sent = []

    class Planner:
        def __init__(self, **kwargs):
            assert kwargs["max_tokens"] == 192
            assert kwargs["max_retries"] == 0

        async def ainvoke(self, messages, **kwargs):
            sent.append(json.loads(messages[1][1]))
            return SimpleNamespace(
                content='{"actions":["wind"]}', usage_metadata={"total_tokens": 60}
            )

    async def no_hits(q, writer):
        return []

    monkeypatch.setattr(model_planner, "ChatDeepSeek", Planner)
    monkeypatch.setattr(planner, "retrieve", no_hits)
    monkeypatch.setattr(model_planner.settings, "deepseek_api_key", SecretStr("test-only"))
    e = weather.events("杭州", datetime.now(TZ), None)[3]
    history = [Turn(question="问" * 150, answer="答" * 600)] * 3
    plan = asyncio.run(
        planner.decide({"event": e, "question": "适合拍倒影吗？", "history": history})
    )
    assert plan["tokens"] == 60 and plan["todo"] == ["wind"]
    assert sent[0]["最近问答"] == [{"question": "问" * 64, "answer": "答" * 72}] * 3
    assert "trend" not in sent[0]["本场报告"]


def test_shenzhen_nearby_followup(monkeypatch):
    asyncio.run(setup())
    monkeypatch.setattr(atlas, "batch", sample_batch)
    monkeypatch.setattr(weather, "request", sample)
    with TestClient(app) as client:
        snap = client.get("/api/forecast/440300").json()["snapshot"]
        ref = {
            "snapshot_id": snap["id"],
            "day": snap["events"][2]["day"],
            "period": "morning",
            "forecast_model": "ECMWF",
        }
        history = []

        def ask(q, step="查询周边城市霞光"):
            response = client.post(
                "/api/analysis", json={**ref, "question": q, "history": history[-3:]}
            )
            assert response.status_code == 200, response.text
            result = json.loads(response.text.strip().splitlines()[-1][6:])
            assert result["steps"] == [step]
            assert result["topic"]["period"] == "evening"
            answer = result["answer"][0]
            history.append({**ref, "question": q, "answer": answer, "topic": result["topic"]})
            history[-1]["answer"] = answer[:72]
            return answer

        first = ask("深圳隔壁几个城市也都有晚霞吗？")
        assert "香港" in first and "东莞" in first and "晚霞（ECMWF）" in first and "插值" in first
        source = ask("你的数据从哪里来的，靠谱吗？", "核对预报来源与局限")
        assert all(word in source for word in ("Open-Meteo", "ECMWF IFS", "插值", "局地低云"))
        assert len(source) <= ANSWER_LIMIT
        second = ask("其他城市呢")
        assert "香港" not in second and "东莞" not in second and "插值" in second

        async def empty(*args):
            return []

        monkeypatch.setattr(atlas, "regional", empty)
        assert "暂缺区域" in ask("其他城市呢")


@pytest.mark.parametrize(
    ("previous", "expected"),
    [
        ("周边城市的晚霞如何？", "区域趋势"),
        ("AOD 怎么看？", "CAMS Global"),
        ("能见度有多高？", "组合预报"),
        ("日落时间呢？", "Astral"),
        ("晚霞如何？", "NCEP GFS"),
    ],
)
def test_source_followup_without_model(previous, expected, monkeypatch):
    monkeypatch.setattr(model_planner.settings, "deepseek_api_key", SecretStr("test-only"))
    monkeypatch.setattr(planner, "retrieve", lambda *args: pytest.fail("来源说明无需召回"))
    e = weather.events("440300", datetime.now(TZ), None)[3].for_model("GFS")
    state = {
        "event": e,
        "question": "靠谱吗？",
        "history": [Turn(question=previous, answer="无关数字 999")],
    }
    result = asyncio.run(graph.ainvoke(state))
    assert expected in result["answers"][0] and "999" not in result["answers"][0]
    assert result["tokens"] == 0
