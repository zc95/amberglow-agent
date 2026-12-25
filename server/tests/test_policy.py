import asyncio
import json
import shutil
from collections import Counter
from datetime import datetime
from types import SimpleNamespace

import pytest
from pydantic import SecretStr

from app.agent import model_planner, planner
from app.agent.contracts import NAMES, parse_plan
from app.agent.graph import graph
from app.agent.policy import PolicyStore, store
from app.core.config import ROOT
from app.domain.astronomy import TZ
from app.infrastructure import weather


def test_reload_and_keep_last_valid_configuration(tmp_path):
    for folder in ("config", "prompts"):
        shutil.copytree(ROOT / folder, tmp_path / folder)
    local = PolicyStore(tmp_path)
    original = local.current()
    path = tmp_path / "config/agent.yaml"
    source = path.read_text()
    path.write_text(source.replace("mode: photography", "mode: weather_only"))
    restricted = local.current()
    assert restricted.policy.mode == "weather_only" and original.policy.mode == "photography"
    assert "后期" not in str(restricted.policy.suggestions(True))
    suggestions = original.policy.suggestions(True)
    assert [item["label"] for item in suggestions[:3]] == ["气象", "周边", "参数"]
    counts = Counter(item["topic"] for item in suggestions)
    assert set(counts) == {"weather", *original.policy.topics}
    assert counts.pop("weather") == 4
    assert all(2 <= count <= 3 for count in counts.values())
    questions = {item["question"] for item in suggestions}
    assert len(questions) == len(suggestions)
    assert "可以拍长曝光吗？" not in questions
    assert {"{city}周边城市的{period}怎么样？", "拍霞光，光圈和 ISO 怎么设？"} <= questions
    assert all("ND" not in q and q != "为什么这么判断？" for q in questions)
    assert all(item["topic"] == "weather" for item in restricted.policy.suggestions(True))
    assert "后期" not in str(original.policy.suggestions(False))
    assert "器材" in str(original.policy.suggestions(False))
    path.write_text("mode: [")
    assert local.current() is restricted
    path.write_text(source.replace("model_tokens: 192", "model_tokens: 9999"))
    assert local.current() is restricted
    path.write_text(source)
    (tmp_path / "prompts/system.md").write_text("新的身份与范围")
    assert local.current().system == "新的身份与范围"


def test_only_configured_topic_aliases_are_accepted():
    policy = store.current().policy
    edit = parse_plan('{"actions":["editing"],"topic":"editing"}', policy)
    assert edit.actions == ["shooting"] and edit.topic == "editing"
    for invalid in (
        '{"actions":["write"]}',
        '{"actions":["editing"],"topic":"workflow"}',
        '{"actions":["editing"],"url":"external"}',
    ):
        with pytest.raises(ValueError):
            parse_plan(invalid, policy)


def test_scope_applies_after_planning(monkeypatch):
    instructions = store.current()
    event = weather.events("杭州", datetime.now(TZ), None)[3]
    prompt = []

    class Planner:
        response = {
            "actions": ["editing"],
            "topic": "editing",
            "explanation": "先调整白平衡，再局部降低黄色饱和度。",
        }

        def __init__(self, **kwargs):
            assert kwargs["max_tokens"] == 160

        async def ainvoke(self, messages, **kwargs):
            prompt.append(messages)
            return SimpleNamespace(
                content=json.dumps(self.response), usage_metadata={"total_tokens": 123}
            )

    async def empty(*args):
        return []

    monkeypatch.setattr(model_planner, "ChatDeepSeek", Planner)
    monkeypatch.setattr(model_planner.settings, "deepseek_api_key", SecretStr("offline"))
    monkeypatch.setattr(planner, "retrieve", empty)

    def ask(q="晚霞偏黄，怎么调得自然？", **updates):
        policy = instructions.policy.model_copy(update={"model_tokens": 160, **updates})
        monkeypatch.setattr(
            planner.store, "current", lambda: instructions.model_copy(update={"policy": policy})
        )
        return asyncio.run(graph.ainvoke({"event": event, "question": q}))

    assert "白平衡" in ask()["answers"][0]
    assert "examples" not in prompt[-1][0][1]
    assert ask(mode="weather_only")["steps"] == [NAMES["unsupported"]]
    assert ask(topics={"equipment": "只答器材"})["answers"] == [instructions.policy.refusal]
    assert "只依据知识卡" in ask(allow_general_advice=False)["answers"][0]
    answer = ask("上海外滩的照片怎么调色？")
    assert "白平衡" in answer["answers"][0]
    assert json.loads(prompt[-1][1][1])["本场报告"] == {}
    Planner.response = {"actions": ["direction"]}
    assert "未开启" in ask("太阳方向有遮挡吗？", direction_lookup=False)["answers"][0]
    Planner.response = {"actions": ["unsupported"]}
    assert ask("周末吃火锅选哪家", refusal="只聊摄影。")["answers"] == ["只聊摄影。"]
