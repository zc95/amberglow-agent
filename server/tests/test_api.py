import asyncio
from datetime import datetime, timedelta

import httpx
from fastapi.testclient import TestClient
from openai import AsyncOpenAI
from pydantic import SecretStr

from app.core.config import settings
from app.db.models import Base
from app.db.session import engine
from app.domain.astronomy import TZ
from app.domain.forecast import MODELS
from app.infrastructure import atlas, weather
from app.main import app
from tests.forecast_stream import read_forecast


async def setup():
    async with engine.begin() as conn:
        await conn.run_sync(Base.metadata.create_all)
    await engine.dispose()


async def sample(*args):
    start = datetime.now(TZ).replace(hour=0, minute=0, second=0, microsecond=0)
    times = [(start + timedelta(hours=n)).strftime("%Y-%m-%dT%H:00") for n in range(72)]
    data = {
        "latitude": 31.3,
        "longitude": 120.6,
        "hourly": {"time": times},
        "hourly_units": {},
        "utc_offset_seconds": 28800,
    }
    for m in MODELS.values():
        for f, v in weather.FIELDS.items():
            k = f"{v}_{m}"
            data["hourly"][k] = [{"low": 13, "mid": 65, "high": 50, "wind": 2}[f]] * 72
            data["hourly_units"][k] = "m/s" if f == "wind" else "%"
    return data


async def sample_batch(client, locations, endpoint, *, surface=False, air_slots=(), cloud_slots=()):
    row = await sample()
    row["hourly_units"][atlas.AOD] = ""
    row["hourly_units"][atlas.PM25] = "μg/m³"
    row["hourly"][atlas.PM25] = [12.3] * 72
    row["hourly"][atlas.AOD] = [0.16] * 72
    return datetime.now(TZ), [row] * (len(locations) if locations else atlas.SIZE**2)


# 验证多次请求复用同一个模型客户端，应用退出时两个客户端都已关闭。
def test_model_client_lifespan(monkeypatch):
    asyncio.run(setup())
    monkeypatch.setattr(settings, "deepseek_api_key", SecretStr("test-only"))
    monkeypatch.setattr(settings, "deepseek_base_url", "https://example.invalid")
    with TestClient(app) as c:
        model = app.state.chat_model.root_async_client
        weather_client = app.state.client
        assert isinstance(model, AsyncOpenAI)
        assert str(model.base_url) == settings.deepseek_base_url
        assert model is not weather_client
        assert not model.is_closed()
        for _ in range(2):
            assert c.get("/api/health").status_code == 200
            assert app.state.chat_model.root_async_client is model
    assert model.is_closed()
    assert weather_client.is_closed


# 用模拟天气数据验证无模型密钥时的预报、聊天配置错误和上游故障处理。
def test_real_routes_offline(monkeypatch, isolated_snapshots):
    monkeypatch.setattr(atlas, "batch", sample_batch)
    asyncio.run(setup())
    monkeypatch.setattr(weather, "clouds", sample)
    monkeypatch.setattr(weather, "surface", sample)
    with TestClient(app) as c:
        assert app.state.chat_model is None
        assert c.get("/api/health").json() == {"ok": True}
        assert "/api/knowledge" not in app.openapi()["paths"]
        assert "/api/analysis" not in app.openapi()["paths"]
        assert c.get("/api/forecast/999999").status_code == 422
        data = read_forecast(c, "/api/forecast/上海")
        assert data["status"] == "live"
        assert "examples" not in data
        snap = data["snapshot"]
        e = snap["events"][3]
        body = {
            "snapshot_id": snap["id"],
            "day": e["day"],
            "period": e["period"],
            "forecast_model": "GFS",
        }
        r = c.post("/api/chat", json={**body, "question": "复查西边方向"})
        assert r.status_code == 503 and r.json()["detail"] == "拍摄助手尚未配置模型密钥。"
        assert c.post("/api/chat", json={**body, "question": "  "}).status_code == 422

        # 模拟天气数据源连接失败。
        async def failed(*args):
            raise httpx.ConnectError("down")

        monkeypatch.setattr(weather, "clouds", failed)
        monkeypatch.setattr(weather, "surface", failed)
        assert read_forecast(c, "/api/forecast/苏州")["status"] == "unavailable"


def test_preserve_snapshot_and_stale(monkeypatch, isolated_snapshots):
    from datetime import UTC

    from sqlalchemy import update

    from app.db import snapshots
    from app.db.models import ForecastSnapshot

    async def age_record(snapshot_id):
        async with snapshots.sessions.begin() as db:
            rec = await db.get(ForecastSnapshot, snapshot_id)
            past = datetime.now(UTC) - timedelta(minutes=16)
            await db.execute(
                update(ForecastSnapshot)
                .where(ForecastSnapshot.id == snapshot_id)
                .values(
                    fetched_at=past,
                    payload={
                        **rec.payload,
                        "fetched_at": past.isoformat(),
                        "cloud_at": past.isoformat(),
                        "surface_at": past.isoformat(),
                    },
                )
            )

    monkeypatch.setattr(atlas, "batch", sample_batch)
    asyncio.run(setup())
    with TestClient(app) as c:
        monkeypatch.setattr(weather, "clouds", sample)
        monkeypatch.setattr(weather, "surface", sample)
        first = read_forecast(c, "/api/forecast/杭州")["snapshot"]
        c.portal.call(age_record, first["id"])

        async def failed(*args):
            raise httpx.ConnectError("down")

        monkeypatch.setattr(weather, "clouds", failed)
        monkeypatch.setattr(weather, "surface", failed)
        assert read_forecast(c, "/api/forecast/杭州")["status"] == "stale"

        async def changed(*args):
            d = await sample()
            for model in MODELS.values():
                d["hourly"]["cloud_cover_low_" + model] = [94] * 72
            return d

        monkeypatch.setattr(weather, "clouds", changed)
        monkeypatch.setattr(weather, "surface", changed)
        result = read_forecast(c, "/api/forecast/杭州")
        assert first["events"][3]["level"] == "较有利"
        assert result["snapshot"]["events"][3]["level"] == "较不利"
        assert result["snapshot"]["id"] != first["id"]
        assert c.portal.call(snapshots.by_id, first["id"]).events[3].models["GFS"].low == 13


def test_snapshot_cleanup_cutoff_and_batch():
    from sqlalchemy import select
    from sqlalchemy.ext.asyncio import create_async_engine

    from app.db.snapshots import ForecastSnapshot, purge_snapshots

    async def run():
        db = create_async_engine("sqlite+aiosqlite://")
        try:
            async with db.begin() as conn:
                await conn.run_sync(Base.metadata.create_all)
                now = datetime.now(TZ)
                await conn.execute(
                    ForecastSnapshot.__table__.insert(),
                    [
                        dict(
                            id=str(age),
                            city="320500",
                            fetched_at=now - timedelta(days=age),
                            payload={},
                        )
                        for age in [9, 8, 7, 0]
                    ],
                )
                assert await purge_snapshots(conn, now, 7, 1) == 1
                assert await purge_snapshots(conn, now, 7) == 1
                assert await purge_snapshots(conn, now, 7) == 0
                assert set(await conn.scalars(select(ForecastSnapshot.id))) == {"7", "0"}
        finally:
            await db.dispose()

    asyncio.run(run())
