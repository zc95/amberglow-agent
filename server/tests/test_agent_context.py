"""只用本地消息和模拟检索结果验证模型请求，不调用模型服务。"""

import asyncio
import json
from types import SimpleNamespace
from unittest.mock import AsyncMock
from uuid import uuid4

import pytest

from app.agent import context
from app.agent.memory import ChatMemory
from app.agent.tools import ToolContext, ToolResult
from app.agent.tools.knowledge import collect, document, resolve_citations
from app.agent.tools.registry import TOOL_SCHEMAS
from app.schemas.chat import ChatRequest, MemoryChange


def request_for_scene(**fields):
    scene = dict(snapshot_id=uuid4(), day="2026-12-29", period="evening", forecast_model="GFS")
    return ChatRequest(
        **scene,
        question="拍晚霞用几档 ND？",
        history=[{**scene, "question": "怎么拍？", "answer": "山" * 700}],
        memory={**scene, "facts": fields},
        profile={"equipment": "索尼 A7M4", "experience": "新手"},
    )


@pytest.mark.parametrize("device", ["佳能 R6", None])
def test_replace_or_forget_clears_summary_without_equipment_field(device):
    body = request_for_scene(summary="带索尼 A7M4 拍夜景")
    memory = ChatMemory(body)
    memory.edit(MemoryChange(profile={"equipment": device}))
    assert memory.reset_history and not memory.history
    assert memory.profile.equipment == device and memory.profile.experience == "新手"
    assert memory.facts.summary is None
    assert "索尼" not in context.memory_context(memory)


def test_separate_temporary_device_and_new_summary_survive():
    memory = ChatMemory(request_for_scene(equipment="手机", summary="昨天用索尼"))
    memory.edit(MemoryChange(profile={"equipment": "佳能"}, summary="今天拍花"))
    assert memory.facts.equipment == "手机"
    assert memory.facts.summary == "今天拍花"
    assert memory.profile.equipment == "佳能"


def test_same_preference_keeps_history():
    memory = ChatMemory(request_for_scene(summary="拍花"))
    memory.edit(MemoryChange(profile={"equipment": "索尼 A7M4"}))
    assert memory.facts.summary == "拍花"
    assert not memory.reset_history and memory.history


@pytest.mark.parametrize("equipment", [None, "这次只带手机"])
@pytest.mark.parametrize("replacement", [None, "相机"])
def test_local_edit_drops_summary_even_if_wording_differs(equipment, replacement):
    memory = ChatMemory(
        request_for_scene(equipment=equipment, summary="今天用手机拍倒影", experience="入门")
    )
    memory.edit(MemoryChange(equipment=replacement))
    assert memory.reset_history and not memory.history
    assert memory.facts.summary is None and memory.facts.equipment == replacement
    assert memory.facts.experience == "入门" and memory.profile.equipment == "索尼 A7M4"
    assert not memory.profile_patch and "手机" not in context.memory_context(memory)


def test_tool_cost_reduces_history_and_evidence(monkeypatch):
    body = request_for_scene()
    ctx = ToolContext(SimpleNamespace(city="320500", events=[]), ChatMemory(body), scene=body)
    tools = [s for s in TOOL_SCHEMAS if s["function"]["name"] != "get_nearby_glow"]
    hits = [
        SimpleNamespace(
            chunk_id=i,
            document_id=1,
            title="曝光",
            body="云" * 420,
            section_line=i,
            page_start=None,
            page_end=None,
            source_urls=[],
        )
        for i in range(1, 4)
    ]
    result = ToolResult(
        "id", "search_knowledge", {"passages": collect(ctx, [document(hit) for hit in hits])}, 1
    )
    evidence = (result, json.dumps({"query": body.question}, ensure_ascii=False))
    compress = AsyncMock()
    monkeypatch.setattr(ctx.memory, "compress_if_needed", compress)
    normal = asyncio.run(context.build_messages(None, body, ctx, [], tools))
    assert body.history[0].answer in [m["content"] for m in normal]
    messages = asyncio.run(context.build_messages(None, body, ctx, [], tools, evidence))
    compress.assert_awaited_with(None, 0)
    assert [m["role"] for m in messages] == ["system", "user", "user", "assistant", "tool"]
    cost = sum(context.estimate_tokens(m["content"]) for m in messages[:-2])
    cost += context.json_cost(messages[-2:]) + context.json_cost(tools)
    assert cost + context.MAX_OUTPUT_TOKENS + context.RESERVED_TOKENS <= context.TOKEN_BUDGET
    selected = json.loads(messages[-1]["content"])["passages"]
    assert 0 < len(selected) < 3
    assert all(p["text"] == "云" * 420 for p in selected)
    text, refs = resolve_citations("结论【1】【3】【999】", ctx)
    assert text == "结论【1】" and [ref["chunk_id"] for ref in refs] == [1]


def test_oversized_required_tool_result_stops_before_model():
    body = request_for_scene()
    ctx = ToolContext(SimpleNamespace(city="320500", events=[]), ChatMemory(body), scene=body)
    with pytest.raises(context.ContextBudgetError):
        asyncio.run(
            context.build_messages(
                None,
                body,
                ctx,
                [{"role": "tool", "tool_call_id": "id", "content": "云" * context.TOKEN_BUDGET}],
                [],
            )
        )


@pytest.mark.parametrize("field", ["snapshot_id", "day", "period", "forecast_model"])
def test_history_and_scene_facts_require_full_scene_match(field):
    body = request_for_scene(equipment="手机")
    other = dict(
        snapshot_id=uuid4(), day=body.day.replace(day=30), period="morning", forecast_model="ECMWF"
    )
    foreign = {field: other[field]}
    body.memory = body.memory.model_copy(update=foreign)
    body.history.insert(0, body.history[0].model_copy(update={**foreign, "question": "外场原话"}))
    memory = ChatMemory(body)
    assert [t.question for t in memory.history] == ["怎么拍？"]
    assert memory.facts.equipment is None
    assert memory.profile.equipment == "索尼 A7M4"


def test_prompt_order_and_whole_recent_turns():
    body = request_for_scene()
    last = body.history[0].model_copy(
        update={"question": "给两个选项", "answer": "一、剪影。二、补光。"}
    )
    body.history.append(last)
    assert context.select_history(body.history, 30) == [last]
    assert context.select_history(body.history, 1) == []
    ctx = ToolContext(SimpleNamespace(city="320500", events=[]), ChatMemory(body), scene=body)
    messages = asyncio.run(context.build_messages(None, body, ctx, [], []))
    assert [m["role"] for m in messages] == [
        "system",
        "user",
        "user",
        "assistant",
        "user",
        "assistant",
        "user",
    ]
    assert "索尼 A7M4" in messages[1]["content"] and "索尼 A7M4" not in messages[0]["content"]
    assert [m["content"] for m in messages[-3:]] == [last.question, last.answer, body.question]
    assert ctx.memory.calls == 0


@pytest.mark.parametrize("outcome", ["valid", "invalid", "timeout"])
def test_memory_compression_once_only_user_facts(outcome):
    body = request_for_scene(summary="拍云海")
    body.history = [
        body.history[0].model_copy(update={"question": q, "answer": "建议租长焦"})
        for q in ("带手机，我习惯早起", "拍远山", "喜欢剪影")
    ]
    memory = ChatMemory(body)
    content = (
        '{"summary":"远山剪影","profile":{"equipment":"旧相机","habit":"早起","preference":"逆光"}}'
    )
    if outcome == "invalid":
        content = '{"summary":"错误摘要","forecast":99}'
    create = AsyncMock(
        return_value=SimpleNamespace(
            usage_metadata={"total_tokens": 38},
            response_metadata={"finish_reason": "stop"},
            text=content,
        )
    )
    if outcome == "timeout":
        create.side_effect = TimeoutError()
    client = SimpleNamespace(ainvoke=create)

    async def run():
        await memory.compress_if_needed(client, retained=3)
        await memory.compress_if_needed(client, retained=0)

    asyncio.run(run())
    create.assert_awaited_once()
    payload = json.loads(create.await_args.args[0][1]["content"])
    assert payload == {
        "facts": {"summary": "拍云海"},
        "questions": ["带手机，我习惯早起", "拍远山", "喜欢剪影"],
    }
    assert memory.profile.equipment == "索尼 A7M4"
    assert memory.tokens == (None if outcome == "timeout" else 38)
    assert memory.updated == (outcome == "valid")
    assert memory.facts.summary == ("远山剪影" if memory.updated else "拍云海")
    assert memory.profile_patch == ({"habit": "早起"} if memory.updated else {})
