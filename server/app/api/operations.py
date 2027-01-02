"""仅提供写入白名单事件的接口。SSE 在结束或断开时计时。"""

from time import perf_counter
from typing import Literal

import httpx
from fastapi import APIRouter, HTTPException, Request, Response
from pydantic import BaseModel, ConfigDict, Field

from app.api.identity import same_origin
from app.api.visitors import visit_info, visitor_key
from app.core.config import settings
from app.db.operations import RequestInfo, record, request_info

router = APIRouter()
Event = Literal[
    "visit",
    "city",
    "sunrise",
    "sunset",
    "GFS",
    "ECMWF",
    "map",
    "assistant",
    "example",
    "ask",
    "stop",
]


class Clicks(BaseModel):
    model_config = ConfigDict(extra="forbid")
    events: list[Event] = Field(min_length=1, max_length=20)
    browser: str = Field(pattern=r"^[0-9a-f]{32}$")


@router.get("/privacy")
async def privacy(response: Response):
    response.headers["Cache-Control"] = "no-store"
    return {
        "tracking": settings.operations_enabled,
        "archive": settings.operations_enabled and settings.operations_archive_enabled,
    }


@router.post("/events", status_code=204)
async def clicks(batch: Clicks, request: Request):
    if not same_origin(request):
        raise HTTPException(403, "仅允许同源请求")
    if not settings.operations_enabled:
        return
    profile = visit_info(request, batch.browser)
    for i, name in enumerate(batch.events):
        # 有跨日和切换网络的情况，每批首条带来源。UV 仍按每日浏览器去重。
        meta = profile if i == 0 or name == "visit" else {"visitor": profile["visitor"]}
        record(
            "click", name, visitor=visitor_key(batch.browser) if name == "visit" else "", meta=meta
        )


class Observe:
    def __init__(self, app):
        self.app = app

    async def __call__(self, scope, receive, send):
        path = scope.get("path", "")
        if (
            not settings.operations_enabled
            or scope["type"] != "http"
            or not path.startswith("/api/")
            or path in ("/api/health", "/api/events", "/api/privacy")
        ):
            return await self.app(scope, receive, send)
        ctx = RequestInfo()
        token = request_info.set(ctx)
        start = perf_counter()
        code = 0
        complete = False

        async def forward(message):
            nonlocal code, complete
            if message["type"] == "http.response.start":
                code = message["status"]
                if not any(k == b"x-request-id" for k, _ in message["headers"]):
                    message["headers"].append((b"x-request-id", ctx.rid.encode()))
            await send(message)
            if message["type"] == "http.response.body" and not message.get("more_body"):
                complete = True

        try:
            await self.app(scope, receive, forward)
        except Exception as exc:
            ctx.status = "error"
            ctx.meta["error"] = type(exc).__name__
            raise
        finally:
            route = getattr(scope.get("route"), "path", "")
            # 部分 FastAPI 版本在子路由上只保留相对模板，不使用用户输入的原始 URL。
            if not route or route == "/{page:path}":
                route = "/api/*"
            elif not route.startswith("/api/"):
                route = "/api" + route
            method = scope["method"]
            if method not in ("GET", "HEAD", "POST", "DELETE", "OPTIONS", "PATCH", "PUT"):
                method = "OTHER"
            name = f"{method} {route}"
            status = ctx.status or (
                f"http_{code}" if code >= 400 else "ok" if complete else "cancelled"
            )
            record(
                ctx.kind,
                name,
                status,
                code=code or 500,
                ms=round((perf_counter() - start) * 1000),
                amount=ctx.amount,
                meta=ctx.meta,
            )
            request_info.reset(token)


def chat_result(report):
    if not (ctx := request_info.get()):
        return
    ctx.kind = "chat"
    ctx.status = report["status"]
    calls = [s for s in report["steps"] if "model" in s]
    ctx.meta.update(report)
    for key in ("input", "output", "cached"):
        ctx.meta[key] = sum(c.get(key, 0) for c in calls)
    ctx.meta["incomplete"] = report["cost_nano"] is None
    ctx.amount = sum(c.get("cost_nano", 0) for c in calls) / 1e9


def number(headers, key):
    try:
        value = float(headers.get("x-ratelimit-" + key, ""))
        return value if 0 <= value <= 1e12 else None
    except (ValueError, TypeError):
        return None


class WeatherClient(httpx.AsyncClient):
    async def send(self, request, **kwargs):
        if not settings.operations_enabled or not request.url.path.startswith("/v1/"):
            return await super().send(request, **kwargs)
        params = request.url.params
        source = (
            "air"
            if "air-quality" in request.url.path
            else "cloud"
            if "models" in params
            else "surface"
        )
        ctx = request_info.get()
        start = perf_counter()
        code = 0
        meta = {"origin": ("map" if ctx.kind == "api" else ctx.kind) if ctx else "other"}
        status = "error"
        try:
            response = await super().send(request, **kwargs)
            code = response.status_code
            status = "ok" if code < 400 else f"http_{code}"
            for key in ("cost", "limit", "window", "remaining", "reset"):
                if (n := number(response.headers, key)) is not None:
                    meta[key] = n
            return response
        except httpx.RequestError as exc:
            status = "blocked" if request.extensions.get("local_limit") else type(exc).__name__
            raise
        finally:
            estimate = params.get("latitude", "").count(",") + 1
            amount = meta.get("cost", 0 if code == 429 or status == "blocked" else estimate)
            if ctx and ctx.kind != "chat":
                ctx.amount += amount
            record(
                "weather",
                source,
                status,
                code=code,
                ms=round((perf_counter() - start) * 1000),
                amount=amount,
                meta=meta,
            )
