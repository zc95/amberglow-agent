import asyncio
from datetime import datetime, timedelta
from types import SimpleNamespace

import pytest
from fastapi.testclient import TestClient
from pydantic import SecretStr, ValidationError

from app.agent import model_planner, planner
from app.core.config import Settings, settings
from app.domain.astronomy import TZ
from app.domain.forecast import solar_event
from app.main import app


def test_invalid_production_config():
    with pytest.raises(ValidationError, match="ACCESS_PASSWORD"):
        Settings(environment="production", access_password="")


def test_access_control(monkeypatch):
    password = "test-password-only"
    monkeypatch.setattr(settings, "access_password", SecretStr(password))
    with TestClient(app) as c:
        assert c.get("/api/knowledge").status_code == 401
        auth = ("forecast", password)
        assert c.get("/api/knowledge", auth=auth).status_code == 200
        assert (
            c.post(
                "/api/analysis", json={}, auth=auth, headers={"sec-fetch-site": "cross-site"}
            ).status_code
            == 403
        )


@pytest.mark.parametrize(
    "response", ['{"actions":["write"]}', '{"actions":["forecast"],"latitude":0}', "not json"]
)
def test_planner_cannot_supply_tool_arguments(monkeypatch, response):
    class InvalidPlanner:
        def __init__(self, **kwargs):
            pass

        async def ainvoke(self, *args, **kwargs):
            return SimpleNamespace(content=response, usage_metadata={})

    monkeypatch.setattr(model_planner, "ChatDeepSeek", InvalidPlanner)
    monkeypatch.setattr(settings, "deepseek_api_key", SecretStr("unit-test-no-network"))
    output = asyncio.run(
        planner.decide(
            {
                "question": "几点拍？",
                "event": solar_event(
                    "苏州", datetime.now(TZ).date() + timedelta(days=1), "morning"
                ),
            }
        )
    )
    assert output["todo"] == ["time"] and "切换规则" in output["mode"]
