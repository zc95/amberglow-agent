"""CI 专用。生产镜像不包含 tests，禁止此入口使用正式数据库及密钥。"""

import os

if (
    os.environ.get("DEEPSEEK_API_KEY") != ""
    or os.environ.get("DATABASE_URL") != "sqlite+aiosqlite:///./ci.db"
):
    raise RuntimeError("请使用隔离的 CI 配置")
from app.infra import atlas, runs, weather  # noqa: E402
from app.main import app  # noqa: E402, F401
from tests.test_api import sample, sample_batch  # noqa: E402

weather.request = weather.surface = weather.clouds = sample

atlas.batch = sample_batch


async def offline(client):
    return runs.Batches({})


runs.current = offline
