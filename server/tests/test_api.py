import asyncio
import json
from datetime import datetime, timedelta

import httpx
from fastapi.testclient import TestClient

from app.db.models import Base
from app.db.session import engine
from app.domain.astronomy import TZ
from app.domain.forecast import MODELS
from app.infrastructure import atlas, weather
from app.main import app
from app.rag.knowledge import cards, search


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


async def sample_batch(client, locations, endpoint):
    row = await sample()
    row["hourly_units"][atlas.AOD] = ""
    row["hourly_units"][atlas.PM25] = "μg/m³"
    row["hourly"][atlas.PM25] = [12.3] * 72
    row["hourly"][atlas.AOD] = [0.16] * 72
    return datetime.now(TZ), [row] * (len(locations) if locations else atlas.SIZE**2)


def test_real_routes_offline(monkeypatch):
    monkeypatch.setattr(atlas, "batch", sample_batch)
    asyncio.run(setup())
    monkeypatch.setattr(weather, "request", sample)
    with TestClient(app) as c:
        assert c.get("/api/health").json()["agent"] == "规则分析"
        assert c.get("/api/forecast/999999").status_code == 422
        data = c.get("/api/forecast/上海").json()
        assert data["status"] == "live"
        snap = data["snapshot"]
        e = snap["events"][3]
        body = {"snapshot_id": snap["id"], "day": e["day"], "period": e["period"]}
        r = c.post("/api/analysis", json={**body, "question": "复查西边方向"})
        lines = [json.loads(x[6:]) for x in r.text.splitlines() if x.startswith("data: ")]
        assert lines[-1]["mode"] == "规则分析" and len(lines[-1]["steps"]) == 2
        assert c.post("/api/analysis", json={**body, "question": "  "}).status_code == 422

        async def failed(*args):
            raise httpx.ConnectError("down")

        monkeypatch.setattr(weather, "request", failed)
        assert c.get("/api/forecast/苏州").json()["status"] == "unavailable"


def test_cards():
    assert len(cards()) == 20
    assert all(c["sources"] for c in cards())
    assert search("低云为什么会挡光")[0]["id"] in {"WX-02", "WX-03"}


def test_preserve_snapshot_and_stale(monkeypatch):
    from datetime import UTC

    from sqlalchemy import update

    from app.db import snapshots
    from app.db.models import ForecastSnapshot
    from app.db.session import sessions

    async def age_record(snapshot_id):
        async with sessions.begin() as db:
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
        monkeypatch.setattr(weather, "request", sample)
        first = c.get("/api/forecast/杭州").json()["snapshot"]
        c.portal.call(age_record, first["id"])

        async def failed(*args):
            raise httpx.ConnectError("down")

        monkeypatch.setattr(weather, "request", failed)
        assert c.get("/api/forecast/杭州").json()["status"] == "stale"

        async def changed(*args):
            d = await sample()
            for model in MODELS.values():
                d["hourly"]["cloud_cover_low_" + model] = [94] * 72
            return d

        monkeypatch.setattr(weather, "request", changed)
        result = c.get("/api/forecast/杭州?refresh=true").json()
        assert first["events"][3]["level"] == "较有利"
        assert result["snapshot"]["events"][3]["level"] == "较不利"
        assert result["snapshot"]["id"] != first["id"]
        assert c.portal.call(snapshots.by_id, first["id"]).events[3].models["GFS"].low == 13
