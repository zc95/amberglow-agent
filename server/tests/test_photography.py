import asyncio
import json
from datetime import datetime
from types import SimpleNamespace

import pytest
from pydantic import SecretStr

from app.agent import model_planner
from app.agent.contracts import NAMES
from app.agent.graph import graph
from app.agent.guardrails import validated_advice
from app.agent.memory import Turn
from app.domain.astronomy import TZ
from app.infrastructure import weather
from app.rag.knowledge import search


def run(question, history=None):
    event = weather.events("上海", datetime.now(TZ), None)[3]
    return asyncio.run(
        graph.ainvoke({"question": question, "event": event, "history": history or []})
    )


# 在模型客户端边界替换响应，下游仍要经过真实的计划解析、引用校验和工具执行。
def mock_planner(monkeypatch, response, captured=None):
    class Fake:
        def __init__(self, **kwargs):
            assert kwargs["max_tokens"] == 192

        async def ainvoke(self, messages, **kwargs):
            assert "equipment" in messages[0][1]
            if captured is not None:
                captured.append(json.loads(messages[-1][1]))
            if response is None:
                raise TimeoutError()
            return SimpleNamespace(
                content=json.dumps(response), usage_metadata={"total_tokens": 300}
            )

    monkeypatch.setattr(model_planner, "ChatDeepSeek", Fake)
    monkeypatch.setattr(model_planner.settings, "deepseek_api_key", SecretStr("test-only"))


@pytest.mark.parametrize(
    "question,key,subject",
    [
        ("晚上需要带nd滤镜吗", "WX-19", "减光镜"),
        ("晚上拍摄要用三脚架吗", "WX-20", "三脚架"),
    ],
)
@pytest.mark.parametrize("response", [None, {"actions": ["forecast", "wind"]}])
def test_equipment_even_when_planner_fails(monkeypatch, question, key, subject, response):
    mock_planner(monkeypatch, response)
    result = run(question)
    assert result["steps"] == [NAMES["shooting"]]
    assert result["card"]["id"] == key
    answer = "".join(result["answers"])
    assert subject in answer and "GFS" not in answer and len(answer) <= 180


def test_followup_and_mixed_request(monkeypatch):
    text = "没带三脚架时可以找稳固支撑，使用延时快门。"
    mock_planner(monkeypatch, {"actions": ["shooting"], "card": "WX-20", "explanation": text})
    previous = Turn(question="晚上拍摄要用三脚架吗", answer="建议带。")
    result = run("那没带怎么办", [previous])
    assert result["answers"] == [text] and result["card"]["id"] == "WX-20"
    mock_planner(
        monkeypatch,
        {
            "actions": ["wind", "forecast", "shooting"],
            "card": "WX-20",
            "explanation": "建议带三脚架。",
        },
    )
    result = run("晚上风速多少，要带三脚架吗？")
    assert result["steps"] == [NAMES["shooting"], NAMES["wind"]]
    assert "三脚架" in result["answers"][0] and "风速" in result["answers"][1]


def test_technique_without_citation_and_invalid_evidence(monkeypatch):
    text = "可以把前景放在画面下方，给天空留出空间。"
    mock_planner(monkeypatch, {"actions": ["shooting"], "topic": "technique", "explanation": text})
    result = run("晚霞有什么构图技巧？")
    assert result["answers"] == [text] and result["card"] is None
    mock_planner(monkeypatch, {"actions": ["shooting"], "card": "WX-99", "explanation": "错误引用"})
    result = run("怎么选镜头")
    assert result["card"] is None and "错误引用" not in result["answers"][0]
    assert not search("想换个拍日出的三脚架有推荐吗")


@pytest.mark.parametrize(
    "text",
    [
        "单人先试 f/2.8，想带环境就收到 f/4～f/5.6。",
        "可从 F1.8 到 2.8 试起，也可以用 Ｆ／４。",
        "用 24–70mm 镜头，快门 1/125 秒，ISO 100–400。",
        "曝光补偿试试 +0.3EV，白平衡 5500K，慢门用 ND8。",
    ],
)
def test_camera_settings_are_advice(text):
    assert validated_advice(text, "参数怎么设") == text


@pytest.mark.parametrize(
    "text",
    [
        "低云 27％，用 f/2.8。",
        "风速 5m/s。",
        "日出 06:50。",
        "降水量 2mm。",
        "保证有霞。",
        "AOD 为 0.23。",
        "镜头价格 500 元。",
    ],
)
def test_advice_cannot_invent_readings(text):
    safe = "人像先试 f/2.8。"
    assert validated_advice(text + safe, "用多大光圈") == safe
    assert not validated_advice(safe + "看 https://example.org", "用多大光圈")


def test_portrait_aperture_followup(monkeypatch):
    first = "可以给老婆拍人像吗 带多大光圈"
    second = "用多大光圈拍摄比较好啊"
    text = (
        "给老婆拍单人照，建议先试 f/2.8，对焦靠近镜头的眼睛。背景杂乱时，可以让她离背景远一点，"
        "这样能突出人物。想把身后的朝霞和环境也拍清楚，可以收到 f/4～f/5.6，然后检查快门是否足够快。"
    )
    captured = []
    mock_planner(
        monkeypatch, {"actions": ["technique", "equipment"], "explanation": text}, captured
    )
    history = [Turn(question="天空很亮，前景很暗怎么拍？", answer="可以包围曝光。")]
    assert run(first, history)["answers"] == [text]
    history.append(Turn(question=first, answer=text))
    assert run(second, history)["answers"] == [text]
    assert captured[-1]["上轮提问"] == first
    assert captured[-1]["新问题"] == second
    assert "本场报告" not in captured[-1] and "场次" not in captured[-1]
    assert len(captured[-1]["上轮回答摘要"]) <= 72
    assert 90 < len(text) <= 160


@pytest.mark.parametrize("question", ["参数如何设置", "那参数怎么调？", "参数呢", "这场参数怎么设"])
def test_settings_after_weather(monkeypatch, question):
    captured = []
    text = "拍晚霞先试 f/8 和 ISO 100，检查天空高光是否过曝。"
    mock_planner(monkeypatch, {"actions": ["technique"], "explanation": text}, captured)
    history = [Turn(question="AOD 会影响霞光吗？", answer="气溶胶会影响光线散射。")]
    result = run(question, history)
    assert result["answers"] == [text] and result["card"] is None
    assert captured[0]["拍摄场景"] == "晚霞"
    assert captured[0]["上轮提问"] == history[0].question
    assert captured[0]["新问题"] == question
    assert "本场报告" not in captured[0]


@pytest.mark.parametrize("response", [None, {"actions": ["unsupported"]}])
def test_settings_clarify_instead_of_refusing(monkeypatch, response):
    mock_planner(monkeypatch, response)
    answer = run("参数如何设置")["answers"][0]
    assert "手机" in answer and "相机" in answer
    unrelated = run("路由器参数如何设置")["answers"][0]
    assert "回答范围" in unrelated
