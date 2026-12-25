import os
from tempfile import TemporaryDirectory

_temp = TemporaryDirectory()
os.environ.update(
    DATABASE_URL=f"sqlite+aiosqlite:///{_temp.name}/test.db",
    DEEPSEEK_API_KEY="",
    ENVIRONMENT="local",
    ACCESS_PASSWORD="",
)

import pytest  # noqa: E402


@pytest.fixture(autouse=True)
def offline_batches(monkeypatch):
    from app.infra import runs

    async def offline(client):
        return runs.Batches({})

    monkeypatch.setattr(runs, "current", offline)
