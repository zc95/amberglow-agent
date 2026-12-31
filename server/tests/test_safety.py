import pytest
from fastapi.testclient import TestClient
from pydantic import ValidationError

from app.core.config import Settings
from app.main import app


def test_production_requires_postgres():
    with pytest.raises(ValidationError, match="PostgreSQL"):
        Settings(
            environment="production", database_url="sqlite+aiosqlite:///:memory:", _env_file=None
        )
    Settings(environment="production", database_url="postgresql+psycopg:///test", _env_file=None)


def test_anonymous_access_and_request_protection():
    with TestClient(app) as c:
        for path in ("/api/areas", "/api/chat/examples"):
            response = c.get(path)
            assert response.status_code == 200
            assert "www-authenticate" not in response.headers
        assert (
            c.post("/api/chat", json={}, headers={"sec-fetch-site": "cross-site"}).status_code
            == 403
        )
        assert (
            c.post("/api/chat", content="{}", headers={"content-type": "text/plain"}).status_code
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
