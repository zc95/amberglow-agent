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


def test_model_environment_and_secret_redaction(monkeypatch):
    monkeypatch.setenv("DEEPSEEK_API_KEY", "test-only-secret")
    monkeypatch.setenv("DEEPSEEK_MODEL", "local-model")
    cfg = Settings(_env_file=None)
    assert cfg.deepseek_model == "local-model"
    assert cfg.deepseek_api_key.get_secret_value() == "test-only-secret"
    assert "test-only-secret" not in repr(cfg) + cfg.model_dump_json()
    monkeypatch.setenv("DEEPSEEK_BASE_URL", "not-a-url")
    with pytest.raises(ValidationError, match="deepseek_base_url") as error:
        Settings(_env_file=None)
    assert "test-only-secret" not in str(error.value)
