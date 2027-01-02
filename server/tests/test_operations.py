"""采集不应泄露原文、重复计算缓存或把流内失败显示为成功。"""

import asyncio
import json
from uuid import uuid4

import httpx
from fastapi.testclient import TestClient

from app.api.operations import WeatherClient
from app.core.config import settings
from app.db import operations as ops
from app.main import app


def enable(monkeypatch):
    monkeypatch.setattr(settings, "operations_enabled", True)
    q = asyncio.Queue()
    monkeypatch.setattr(ops, "_queue", q)
    return q


def test_events_are_restricted(monkeypatch):
    q = enable(monkeypatch)
    c = TestClient(app)
    batch = {"events": ["visit", "city"], "browser": uuid4().hex}
    assert c.post("/api/events", json=batch).status_code == 204
    assert (
        c.post("/api/events", json=batch, headers={"origin": "https://cross.example"}).status_code
        == 403
    )
    for bad in ({"other": "secret"}, {"events": ["other"]}, {"events": ["city"] * 21}):
        assert c.post("/api/events", json=batch | bad).status_code == 422
    visit, city = q.get_nowait(), q.get_nowait()
    assert visit["visitor"] and visit["visitor"] != batch["browser"]
    assert city["visitor"] == "" and q.empty()


def test_api_templates_and_chat_errors(monkeypatch):
    q = enable(monkeypatch)
    c = TestClient(app)
    c.get("/api/forecast/999999?private=test")
    entry = q.get_nowait()
    assert entry["name"] == "GET /api/forecast/{city}"
    assert entry["code"] == 422 and "private" not in json.dumps(entry)
    res = c.post("/api/chat", json={"question": "SECRET"})
    item = q.get_nowait()
    assert item["rid"] == res.headers["x-request-id"]
    assert item["kind"] == "chat" and item["status"] == "http_422"
    assert "SECRET" not in json.dumps(item)


def test_quota_headers_and_estimates(monkeypatch):
    q = enable(monkeypatch)

    async def run():
        results = iter(
            [
                httpx.Response(
                    200, headers={"X-RateLimit-Cost": "2.5", "X-RateLimit-Remaining": "15"}
                ),
                httpx.Response(429),
                httpx.Response(200, headers={"X-RateLimit-Cost": "nan"}),
            ]
        )
        async with WeatherClient(transport=httpx.MockTransport(lambda req: next(results))) as cli:
            for _ in range(3):
                await cli.get("https://api.open-meteo.com/v1/forecast?latitude=1,2&models=test")

    asyncio.run(run())
    item = q.get_nowait()
    assert item["amount"] == 2.5 and item["meta"]["remaining"] == 15
    assert q.get_nowait()["amount"] == 0
    assert q.get_nowait()["amount"] == 2


def test_mask():
    assert (
        ops.redact("手机13812345678，邮箱a@example.org，密钥sk-0123456789").count("[已隐藏]") == 3
    )


def test_dialogues_delete_and_rollback(monkeypatch):
    """在独立的 PG 测试池中验证原文归档、场次清空和遗忘后的版本保护。"""
    from datetime import date

    from app.db import chat_memory
    from app.schemas.chat import ChatRequest
    from tests.test_memory_postgres import isolated_pool

    async def run():
        async with isolated_pool() as pool:
            owner = uuid4().hex
            body = ChatRequest(
                day=date(2027, 1, 2),
                period="morning",
                forecast_model="GFS",
                snapshot_id=uuid4(),
                question="test@example.org",
            )
            ctx = ops.RequestInfo(kind="chat", city="320500")
            token = ops.request_info.set(ctx)
            try:
                body, rev = await chat_memory.restore(pool, owner, body)
                async with pool.connection() as c:
                    await ops.archive(
                        c,
                        owner,
                        chat_memory.scene_key("320500", body.day, body.period),
                        body.question,
                        "answer",
                    )
                    row = await (
                        await c.execute(
                            "SELECT question,answer FROM ops.messages WHERE rid=%s", (ctx.rid,)
                        )
                    ).fetchone()
                    assert row == {"question": "[已隐藏]", "answer": "answer"}
                await chat_memory.clear(
                    pool, owner, chat_memory.scene_key("310000", body.day, body.period)
                )
                async with pool.connection() as c:
                    assert await (
                        await c.execute("SELECT 1 FROM ops.messages WHERE rid=%s", (ctx.rid,))
                    ).fetchone()
                await chat_memory.clear(
                    pool, owner, chat_memory.scene_key("320500", body.day, body.period)
                )
                async with pool.connection() as c:
                    assert not await (
                        await c.execute("SELECT 1 FROM ops.messages WHERE rid=%s", (ctx.rid,))
                    ).fetchone()
                    assert await chat_memory.version(c, owner) != rev
            finally:
                ops.request_info.reset(token)
                await chat_memory.clear(pool, owner)

    enable(monkeypatch)
    monkeypatch.setattr(settings, "operations_archive_enabled", True)
    asyncio.run(run())


def test_warning_events_exclude_free_text(monkeypatch):
    import logging

    q = enable(monkeypatch)
    handler = ops.WarningEvents()
    for template, args in [
        ("ignored %s", ("private",)),
        ("weather_unavailable city=%s error=%s", ("private", "ReadTimeout")),
    ]:
        handler.emit(logging.LogRecord("app", logging.WARNING, "", 1, template, args, None))
    item = q.get_nowait()
    assert item["kind"] == "system" and item["meta"] == {"error": "ReadTimeout"}
    assert "private" not in json.dumps(item) and q.empty()


def test_anonymous_device_and_network(monkeypatch):
    from app.api.visitors import device, network, visitor_key

    assert network("2001:db8:abcd:7:8::9") == "2001:db8:abcd::/48"
    assert network("::ffff:10.11.12.13") == "10.11.12.0/24"
    assert network("unknown") == ""
    assert device("iPhone OS Mobile/15 MicroMessenger/8.0")["browser"] == "微信 8"
    assert device("Macintosh Mobile/15")["device"] == "平板"
    assert device("Android Chrome/136.1 Mobile")["os"] == "Android"
    assert visitor_key("malformed") == ""
    q = enable(monkeypatch)
    browser = uuid4().hex
    with_agent = TestClient(app, client=("10.11.12.13", 1234))
    response = with_agent.post(
        "/api/events",
        headers={
            "X-Forwarded-For": "8.8.8.8",
            "User-Agent": "Macintosh Chrome/131.2 unique-agent-text",
        },
        json={"events": ["visit", "map"], "browser": browser},
    )
    assert response.status_code == 204
    visit, action = q.get_nowait(), q.get_nowait()
    assert visit["meta"] == dict(
        network="10.11.12.0/24",
        device="电脑",
        browser="Chrome 131",
        os="macOS",
        visitor=visitor_key(browser),
    )
    assert action["meta"] == {"visitor": visitor_key(browser)}
    assert "unique-agent-text" not in json.dumps(visit)


def test_exact_ip_distinguishes_addresses_not_shared_browsers(monkeypatch):
    from pydantic import SecretStr

    from app.api.visitors import ip_tag

    q = enable(monkeypatch)
    assert ip_tag("192.0.2.10") == ""
    monkeypatch.setattr(settings, "operations_ip_key", SecretStr("X" * 32))
    assert ip_tag("192.0.2.10") == ip_tag("::ffff:192.0.2.10")
    assert ip_tag("invalid") == ""
    first, second = uuid4().hex, uuid4().hex
    sessions = []
    for ip, key in [("192.0.2.10", first), ("192.0.2.10", second), ("192.0.2.11", first)]:
        c = TestClient(app, client=(ip, 1234))
        assert c.post("/api/events", json={"events": ["visit"], "browser": key}).status_code == 204
        visit = q.get_nowait()
        assert ip not in json.dumps(visit)
        c.post("/api/chat", json={}, headers={"x-ag-visit": key})
        chat = q.get_nowait()
        assert chat["meta"]["visitor"] == visit["meta"]["visitor"]
        assert not {"network", "ip_tag", "device"} & chat["meta"].keys()
        sessions.append(visit)
    a, b, c = sessions
    assert a["meta"]["ip_tag"] == b["meta"]["ip_tag"] != c["meta"]["ip_tag"]
    assert len({r["meta"]["visitor"] for r in sessions}) == 3
    assert a["visitor"] == c["visitor"] != b["visitor"]


def test_ip_display_opt_in_only_on_short_lived_profiles(monkeypatch):
    from ipaddress import ip_address

    from nacl.public import PrivateKey, SealedBox
    from pydantic import SecretStr

    q = enable(monkeypatch)
    secret = PrivateKey.generate()
    monkeypatch.setattr(settings, "operations_ip_key", SecretStr("X" * 32))
    c = TestClient(app, client=("::ffff:192.0.2.10", 1234))
    browser = uuid4().hex
    for pub in ["", "invalid", bytes(secret.public_key).hex()]:
        monkeypatch.setattr(settings, "operations_ip_public_key", pub)
        c.post("/api/events", json={"events": ["visit"], "browser": browser})
        meta = q.get_nowait()["meta"]
        if len(pub) != 64:
            assert "ip_box" not in meta
            continue
        data = SealedBox(secret).decrypt(bytes.fromhex(meta["ip_box"]))
        assert data == bytes.fromhex(meta["visitor"]) + ip_address("192.0.2.10").packed
        assert "192.0.2.10" not in json.dumps(meta)
        c.post("/api/chat", json={}, headers={"x-ag-visit": browser})
        assert "ip_box" not in q.get_nowait()["meta"]


def test_archive_requires_separate_opt_in(monkeypatch):
    from unittest.mock import Mock

    c = TestClient(app)
    res = c.get("/api/privacy")
    assert res.json() == {"tracking": False, "archive": False}
    assert res.headers["cache-control"] == "no-store"
    enable(monkeypatch)
    assert c.get("/api/privacy").json() == {"tracking": True, "archive": False}
    token = ops.request_info.set(ops.RequestInfo())
    try:
        conn = Mock()
        asyncio.run(ops.archive(conn, "owner", "scene", "question", "answer"))
        conn.transaction.assert_not_called()
    finally:
        ops.request_info.reset(token)
    monkeypatch.setattr(settings, "operations_archive_enabled", True)
    assert c.get("/api/privacy").json()["archive"]
    monkeypatch.setattr(settings, "operations_enabled", False)
    assert not c.get("/api/privacy").json()["archive"]
