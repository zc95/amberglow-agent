"""8.1 可选实验的离线测试。用相同的模拟响应验证两套实际 SDK 的请求和结果回传。"""

import asyncio
import json
from datetime import datetime, timedelta
from types import SimpleNamespace

import httpx2 as httpx
import pytest
from pydantic import SecretStr

pytest.importorskip("langchain")
pytest.importorskip("langchain_deepseek")
from scripts import compare_agents as lab  # noqa: E402


def test_compare_agents(monkeypatch, capsys):
    monkeypatch.setattr(lab.settings, "deepseek_api_key", SecretStr("test"))
    monkeypatch.setattr(lab.settings, "deepseek_base_url", "https://model.invalid")
    tomorrow = (datetime.now(lab.TZ).date() + timedelta(days=1)).isoformat()
    requests = []

    async def send(self, request, **kwargs):
        data = json.loads(request.content)
        requests.append(data)
        messages = data["messages"]
        if messages[-1]["role"] == "user":
            calls = []
            for model in ("ECMWF", "GFS"):
                args = {"day": tomorrow, "period": "morning", "forecast_model": model}
                calls.append(
                    {
                        "id": model,
                        "type": "function",
                        "function": {"name": "get_forecast", "arguments": json.dumps(args)},
                    }
                )
            reply = {"role": "assistant", "content": None, "tool_calls": calls}
            reason = "tool_calls"
        else:
            results = {
                m["tool_call_id"]: json.loads(m["content"]) for m in messages if m["role"] == "tool"
            }
            assert results == {"GFS": {"low": 0}, "ECMWF": {"low": 85}}
            reply = {"role": "assistant", "content": "相差 85 个百分点"}
            reason = "stop"
        return httpx.Response(
            200,
            request=request,
            json={
                "id": "offline",
                "model": data["model"],
                "object": "chat.completion",
                "created": 1,
                "choices": [{"index": 0, "message": reply, "finish_reason": reason}],
                "usage": {"prompt_tokens": 100, "completion_tokens": 10, "total_tokens": 110},
            },
        )

    monkeypatch.setattr(httpx.AsyncClient, "send", send)
    monkeypatch.setattr(
        lab, "get_forecast", lambda snap, args: {"low": 0 if args.forecast_model == "GFS" else 85}
    )
    asyncio.run(lab.compare(SimpleNamespace(city="330200"), ["compare"]))
    assert len(requests) == 4
    for field in ("model", "tools", "messages", "temperature", "max_tokens", "thinking"):
        assert requests[0][field] == requests[2][field]
    output = capsys.readouterr().out
    assert output.count("模型 2 次 | 工具 2 次 | 误调 0 漏调 0") == 2
    assert output.count("220 tokens") == 2
    assert output.count("相差 85 个百分点") == 2
