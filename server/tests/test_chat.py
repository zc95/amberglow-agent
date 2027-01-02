"""示例全站共享，聊天按当前场次校验。"""

import json
from types import SimpleNamespace
from unittest.mock import AsyncMock
from uuid import uuid4

import httpx
import pytest
from fastapi.testclient import TestClient
from langchain_deepseek import ChatDeepSeek
from pydantic import SecretStr

from app.agent.tools import knowledge
from app.agent.tools.registry import BOUND_TOOLS
from app.core.config import ROOT, settings
from app.main import app


def test_assistant_capabilities():
    paths = app.openapi()["paths"]
    assert not any(path.startswith("/api/plans") for path in paths)
    assert {tool.name for tool in BOUND_TOOLS} == {
        "get_forecast",
        "get_nearby_places",
        "get_nearby_glow",
        "propose_forecast_switch",
        "edit_memory",
    }


def test_shared_examples():
    client = TestClient(app)
    response = client.get("/api/chat/examples")
    assert response.status_code == 200
    rows = response.json()
    assert rows == json.loads((ROOT / "data/assistant/examples.json").read_text(encoding="utf-8"))
    assert len({row["question"].strip() for row in rows}) == len(rows) >= 6
    assert all(row["label"].strip() and row["topic"].strip() for row in rows)
    assert all(0 < len(row["question"].strip()) <= 100 for row in rows)
    assert client.get("/api/chat/examples?city=440300&period=evening").json() == rows


@pytest.mark.parametrize(
    "overrides",
    [
        {"forecast_model": "other"},
        {"period": "noon"},
        {"question": " "},
        {"question": "云" * 101},
        {"history": []},
        {"operation_id": str(uuid4())},
        {"profile": {"equipment": "索尼"}},
        {"memory": {}},
        {"owner": "伪造身份"},
    ],
)
def test_invalid_chat_parameters(overrides):
    body = {
        "snapshot_id": "405e895c-4084-48f4-bc77-d230117e37d2",
        "day": "2026-12-29",
        "period": "morning",
        "forecast_model": "GFS",
        "question": "低云多少？",
    }
    response = TestClient(app).post("/api/chat", json=body | overrides)
    assert response.status_code == 422
    assert response.json()["detail"][0]["loc"][-1] == next(iter(overrides))


@pytest.mark.parametrize(
    ("outcome", "error"),
    [
        ("stop", None),
        ("length", "长度上限"),
        ("empty", "未返回结果"),
        ("timeout", "超时"),
        ("429", "频繁"),
        ("503", "暂时不可用"),
        ("budget", "今日助手剩余额度不足"),
    ],
)
def test_chat_sdk_to_sse(monkeypatch, outcome, error, caplog):
    """使用真实 SDK 解析模拟上游的流，验证 HTTP 路由只交付完整回答。"""
    caplog.set_level("INFO", logger="uvicorn.error.chat")
    if outcome == "budget":
        monkeypatch.setattr(settings, "chat_daily_cny", 0)
    requests = []

    def upstream(request):
        requests.append(json.loads(request.content))
        if outcome == "timeout":
            raise httpx.ReadTimeout("sensitive", request=request)
        if outcome in ("429", "503"):
            return httpx.Response(int(outcome), json={"error": {"message": "sensitive"}})
        events = []
        if outcome != "empty":
            for delta, reason in [
                ({"role": "assistant", "content": "晚"}, None),
                ({"content": "霞"}, None),
                ({}, outcome),
            ]:
                events.append({"choices": [{"index": 0, "delta": delta, "finish_reason": reason}]})
            events.append(
                {
                    "choices": [],
                    "usage": {"prompt_tokens": 10, "completion_tokens": 2, "total_tokens": 12},
                }
            )
        data = "".join(
            "data: "
            + json.dumps(
                dict(id="test", model="offline", object="chat.completion.chunk", created=1, **event)
            )
            + "\n\n"
            for event in events
        )
        return httpx.Response(
            200, headers={"Content-Type": "text/event-stream"}, text=data + "data: [DONE]\n\n"
        )

    # 仍走应用的客户端生命周期和重试配置，只替换网络传输及本地快照。
    def client(**kwargs):
        return ChatDeepSeek(
            **kwargs, http_async_client=httpx.AsyncClient(transport=httpx.MockTransport(upstream))
        )

    monkeypatch.setattr("app.main.ChatDeepSeek", client)
    monkeypatch.setattr(settings, "deepseek_api_key", SecretStr("offline"))
    monkeypatch.setattr(settings, "deepseek_base_url", "https://example.invalid")
    monkeypatch.setattr(knowledge, "read_release", AsyncMock(return_value=None))
    snap = SimpleNamespace(city="320500", events=[])
    monkeypatch.setattr("app.api.routes.chat.validate_scene", AsyncMock(return_value=snap))
    question = "什么是晚霞？"
    with TestClient(app) as c:
        response = c.post(
            "/api/chat",
            json=dict(
                snapshot_id=str(uuid4()),
                day="2026-12-29",
                period="evening",
                forecast_model="GFS",
                question=question,
            ),
        )
    raw = next(r.message for r in caplog.records if r.message.startswith("chat "))
    trace = json.loads(raw.removeprefix("chat "))
    assert trace["request_id"] == response.headers["x-request-id"]
    if outcome == "budget":
        assert not requests and trace["calls"] == 0 and trace["status"] == "budget"
        assert error in response.text and "天气查询仍可使用" in response.text
        return
    assert trace["calls"] == 1 and trace["steps"][0]["tool"] == "search_knowledge"
    assert "sensitive" not in raw and question not in raw and "offline" not in raw
    if not error:
        assert trace["first_ms"] <= trace["total_ms"] and trace["tokens"] == 12
    if outcome == "429":
        assert trace["steps"][-1]["status"] == "http_429"
    assert response.headers["content-type"].startswith("text/event-stream")
    assert response.headers["x-accel-buffering"] == "no"
    assert len(requests) == 1 and requests[0]["stream"] and requests[0]["tool_choice"] == "auto"
    assert requests[0]["messages"][-1] == {"role": "user", "content": question}
    assert requests[0]["messages"][0]["role"] == "system"
    events = [json.loads(e.removeprefix("data: ")) for e in response.text.strip().split("\n\n")]
    if error:
        assert error in events[-1]["error"] and "sensitive" not in response.text
        assert all("answer" not in e and "profile_patch" not in e for e in events)
    else:
        assert [e["delta"] for e in events if "delta" in e] == ["晚", "霞"]
        assert [e["answer"] for e in events if "answer" in e] == [["晚霞"]]
        assert "steps" not in events[-1] and events[-1]["trace"][-1]["step"] == "生成回答"
        assert events[-1]["tokens"] == 12 and events[-1]["mode"] == "offline"
