"""用模拟模型流跑通固定检索、补查、降级、引用与工具防重。"""

import asyncio
import json
from contextlib import asynccontextmanager
from types import SimpleNamespace
from unittest.mock import AsyncMock
from uuid import uuid4

import pytest

from app.agent.rag.release import Release
from app.agent.tools import knowledge
from app.api.routes.chat import answer_events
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
    snap = SimpleNamespace(city="苏州", events=[])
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

    @asynccontextmanager
    async def stream(**kwargs):
        requests.append(kwargs)
        assert "search_knowledge" not in [t["function"]["name"] for t in kwargs["tools"]]
        if scenario == "loop" or (scenario in ("tool", "duplicate") and len(requests) == 1):
            call = SimpleNamespace(
                type="function",
                id=f"call-{len(requests)}",
                function=SimpleNamespace(name="get_nearby_places", arguments="{}"),
            )
            message = SimpleNamespace(
                tool_calls=[call, call] if scenario == "duplicate" else [call], content=None
            )
            choice = SimpleNamespace(finish_reason="tool_calls", message=message)
        else:
            message = SimpleNamespace(content="看最大放大倍率【1】【9】")
            choice = SimpleNamespace(finish_reason="stop", message=message)

        async def events():
            yield SimpleNamespace(
                type="chunk",
                snapshot=SimpleNamespace(model="offline", usage=None, choices=[choice]),
            )

        yield events()

    client = SimpleNamespace(chat=SimpleNamespace(completions=SimpleNamespace(stream=stream)))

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
        assert "reused" in json.loads(requests[-1]["messages"][-1]["content"])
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
