import os
from tempfile import TemporaryDirectory

_temp = TemporaryDirectory()
# 应用模块在导入时创建配置和数据库引擎，必须先设置临时库并清空模型密钥。
os.environ.update(
    DATABASE_URL=f"sqlite+aiosqlite:///{_temp.name}/test.db",
    DEEPSEEK_API_KEY="",
    ENVIRONMENT="local",
    ACCESS_PASSWORD="",
)

import pytest  # noqa: E402


@pytest.fixture(autouse=True)
def offline_batches(monkeypatch):
    from app.infrastructure import runs

    async def offline(client):
        return runs.Batches({})

    monkeypatch.setattr(runs, "current", offline)
