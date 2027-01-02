"""用模拟模型流跑通固定检索、补查、降级、引用与工具防重。"""

import asyncio
import json
from datetime import datetime, timedelta
from types import SimpleNamespace
from unittest.mock import AsyncMock
from uuid import uuid4

import pytest
from langchain.messages import AIMessageChunk

from app.agent.rag.release import Release
from app.agent.tools import knowledge, nearby
from app.api.routes.chat import answer_events
from app.domain.astronomy import TZ
from app.domain.forecast import VERSION
from app.schemas.chat import ChatRequest


@pytest.mark.parametrize(
    "scenario", ["retry", "timeout", "unavailable", "missing", "duplicate", "tool", "loop"]
)
def test_stream_uses_only_supplied_evidence(monkeypatch, scenario):
    scene = dict(snapshot_id=uuid4(), day="2026-12-29", period="evening", forecast_model="GFS")
    body = ChatRequest(
        **scene,
        question="拍花呢？",
        history=[{**scene, "question": "这支变焦镜头", "answer": "焦段是 70–180"}],
    )
    snap = SimpleNamespace(city="320500", events=[])
    release = AsyncMock(return_value=Release(8, (10, 11)))
    monkeypatch.setattr(knowledge, "read_release", release)
    hit = SimpleNamespace(
        chunk_id=2,
        document_id=10,
        title="近摄",
        body="查看最大放大倍率。",
        section_line=4,
        page_start=None,
        page_end=None,
        source_urls=[],
    )
    search = AsyncMock(
        side_effect={
            "retry": [[], [hit]],
            "missing": [[], []],
            "timeout": TimeoutError(),
            "unavailable": ValueError("private-path"),
            "duplicate": [[hit]],
            "tool": [[hit]],
            "loop": [[hit]],
        }[scenario]
    )
    monkeypatch.setattr(knowledge, "search", search)
    requests = []

    def bind_tools(tools, tool_choice):
        assert "search_knowledge" not in [t["function"]["name"] for t in tools]

        async def stream(messages):
            requests.append(dict(messages=messages, tools=tools, tool_choice=tool_choice))
            if scenario == "loop" or (scenario in ("tool", "duplicate") and len(requests) == 1):
                call = dict(name="get_nearby_places", args={}, id=f"call-{len(requests)}")
                yield AIMessageChunk(
                    content="",
                    tool_calls=[call, call] if scenario == "duplicate" else [call],
                    response_metadata={"finish_reason": "tool_calls"},
                )
            else:
                yield AIMessageChunk(
                    content="看最大放大倍率【1】【9】", response_metadata={"finish_reason": "stop"}
                )

        return SimpleNamespace(astream=stream)

    client = SimpleNamespace(bind_tools=bind_tools)

    async def run():
        return [
            json.loads(row.removeprefix("data: "))
            async for row in answer_events(client, body, snap)
        ]

    events = asyncio.run(run())
    release.assert_awaited_once()
    assert search.await_count == (2 if scenario in ("retry", "missing") else 1)
    for call in search.await_args_list:
        assert call.kwargs["document_ids"] == (10, 11)
        assert call.kwargs["min_similarity"] is not None
    assert len(requests) == {"tool": 2, "loop": 3}.get(scenario, 1)
    assert "private-path" not in str(events)
    last = events[-1]
    if scenario == "loop":
        # 即使上游无视第三轮禁止调用的指令，也不能执行更多工具或再次请求模型。
        assert [r["tool_choice"] for r in requests] == ["auto", "auto", "none"]
        assert [e["tool_call_id"] for e in events if e.get("method") == "get_nearby_places"] == [
            "call-1",
            "call-2",
        ]
        assert "reused" in json.loads(requests[-1]["messages"][-2]["content"])
        assert "error" in last and "answer" not in last
    elif scenario == "duplicate":
        assert "重复" in last["error"] and "answer" not in last
    elif scenario == "tool":
        # 查询候选后开放比较工具，知识库和周边两组调用都应成对保留。
        messages = requests[-1]["messages"][-4:]
        assert [m["role"] for m in messages] == ["assistant", "tool", "assistant", "tool"]
        for call, result in (messages[:2], messages[2:]):
            assert call["tool_calls"][0]["id"] == result["tool_call_id"]
        assert json.loads(messages[-1]["content"])["places"]
        assert "get_nearby_glow" in [t["function"]["name"] for t in requests[-1]["tools"]]
        assert last["answer"] == ["看最大放大倍率【1】"]
    elif scenario == "retry":
        assert search.await_args.args[0] == "这支变焦镜头\n拍花呢？"
        assert last["answer"] == ["看最大放大倍率【1】"]
        assert last["citations"][0]["chunk_id"] == 2
        assert last["trace"][1]["retrieval"]["provided"] == 1
    else:
        assert last["citations"] == [] and last["answer"] == ["看最大放大倍率"]
        assert last["trace"][0]["warning"] == (scenario != "missing")


def test_comparison_from_tool_not_generated_text(monkeypatch):
    now = datetime.now(TZ)
    day = (now + timedelta(days=1)).date()
    args = dict(day=day.isoformat(), period="morning", forecast_model="GFS")
    body = ChatRequest(snapshot_id=uuid4(), question="明早周边哪里好？", **args)
    snap = SimpleNamespace(
        city="320500",
        stale_until=None,
        events=[
            SimpleNamespace(day=now.date(), period="evening", version=VERSION, end=now),
            SimpleNamespace(day=day, period="morning", end=now + timedelta(days=1)),
        ],
    )
    monkeypatch.setattr(knowledge, "read_release", AsyncMock(return_value=Release(8, (10,))))
    monkeypatch.setattr(knowledge, "search", AsyncMock(return_value=[]))
    monkeypatch.setattr(nearby, "comparison_places", lambda _, scope: ["330100"])
    monkeypatch.setattr(nearby, "region_frame", lambda *_: object())
    row = dict(city="杭州", source="地点预报", glow_index=73)
    monkeypatch.setattr(nearby, "place_glow", lambda *_: row)
    calls = iter(
        [
            dict(name="get_nearby_places", args={}, id="a"),
            dict(name="get_nearby_glow", args={**args, "places": ["杭州"]}, id="b"),
        ]
    )

    async def stream(messages):
        call = next(calls, None)
        if call:
            yield AIMessageChunk(
                content="", tool_calls=[call], response_metadata={"finish_reason": "tool_calls"}
            )
        else:
            yield AIMessageChunk(content="请看对比。", response_metadata={"finish_reason": "stop"})

    async def run():
        client = SimpleNamespace(bind_tools=lambda *a, **kw: SimpleNamespace(astream=stream))
        return [
            json.loads(line.removeprefix("data: "))
            async for line in answer_events(client, body, snap)
        ]

    events = asyncio.run(run())
    assert all("components" not in event for event in events[:-1])
    assert events[-1]["components"] == [
        {
            "type": "nearby_glow",
            "version": 1,
            "data": {**args, "readings": [{"key": "330100", **row}]},
        }
    ]


@pytest.mark.parametrize(
    ("first", "last"),
    [
        ("明晚低云量是 4", "5%。"),
        ("火烧云指数为 9", "9."),
        ("日落时间为 17:", "01."),
        ("AOD 为 0.", "83."),
        ("今晚火烧云指数 99", "%。"),
    ],
)
def test_unsupported_weather_never_reaches_stream_or_history(monkeypatch, first, last):
    body = ChatRequest(
        snapshot_id=uuid4(),
        day="2026-12-31",
        period="evening",
        forecast_model="GFS",
        question="明晚苏州低云多少？",
    )
    monkeypatch.setattr(knowledge, "read_release", AsyncMock(return_value=None))

    async def stream(messages):
        yield AIMessageChunk(content=first)
        yield AIMessageChunk(content=last, response_metadata={"finish_reason": "stop"})

    async def run():
        client = SimpleNamespace(bind_tools=lambda *a, **kw: SimpleNamespace(astream=stream))
        return [
            json.loads(line.removeprefix("data: "))
            async for line in answer_events(client, body, SimpleNamespace(city="320500", events=[]))
        ]

    events = asyncio.run(run())
    assert "依据" in events[-1]["error"]
    assert not any("answer" in e or any(c.isdigit() for c in e.get("delta", "")) for e in events)


def test_forget_ends_graph_without_a_second_model_call(monkeypatch):
    from app.agent.runner import Reply, stream_reply

    body = ChatRequest(
        snapshot_id=uuid4(),
        day="2026-12-29",
        period="evening",
        forecast_model="GFS",
        question="忘记设备",
    )
    monkeypatch.setattr(knowledge, "read_release", AsyncMock(return_value=None))
    calls = []

    async def stream(messages):
        calls.append(messages)
        yield AIMessageChunk(
            content="",
            tool_calls=[
                dict(name="edit_memory", args={"profile": {"equipment": None}}, id="forget")
            ],
            response_metadata={"finish_reason": "tool_calls"},
        )

    client = SimpleNamespace(bind_tools=lambda *a, **kw: SimpleNamespace(astream=stream))

    async def run():
        return [
            item
            async for item in stream_reply(client, body, SimpleNamespace(city="320500", events=[]))
        ]

    result = asyncio.run(run())[-1]
    assert isinstance(result, Reply) and "确认" in result.text
    assert len(calls) == 1 and result.memory.pending_forget == ["profile.equipment"]
