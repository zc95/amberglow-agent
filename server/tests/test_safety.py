import pytest
from fastapi.testclient import TestClient
from pydantic import SecretStr, ValidationError

from app.core.config import Settings, settings
from app.main import app


def test_invalid_production_config():
    with pytest.raises(ValidationError, match="ACCESS_PASSWORD"):
        Settings(environment="production", access_password="")


def test_access_control(monkeypatch):
    password = "test-password-only"
    monkeypatch.setattr(settings, "access_password", SecretStr(password))
    with TestClient(app) as c:
        assert c.get("/api/areas").status_code == 401
        auth = ("forecast", password)
        assert c.get("/api/areas", auth=auth).status_code == 200
        assert (
            c.post(
                "/api/chat", json={}, auth=auth, headers={"sec-fetch-site": "cross-site"}
            ).status_code
            == 403
        )
