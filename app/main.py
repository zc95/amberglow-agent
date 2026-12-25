import asyncio
import base64
import secrets
from collections import deque
from contextlib import asynccontextmanager

import httpx
from fastapi import FastAPI, HTTPException, Request
from fastapi.responses import FileResponse, JSONResponse, Response
from fastapi.staticfiles import StaticFiles
from starlette.middleware.trustedhost import TrustedHostMiddleware

from app.api.routes import api
from app.config import ROOT, settings
from app.infra import sky_cache
from app.infra.database import engine
from app.services.knowledge import index


@asynccontextmanager
async def lifespan(app: FastAPI):
    await asyncio.to_thread(index)
    app.state.calls = deque()
    async with httpx.AsyncClient(
        timeout=httpx.Timeout(10, connect=5),
        event_hooks={"request": [sky_cache.reserve], "response": [sky_cache.cooldown]},
    ) as client:
        app.state.client = client
        yield
    await engine.dispose()


app = FastAPI(
    title="朝晚霞预报 API",
    version="0.1.0",
    lifespan=lifespan,
    docs_url=None,
    redoc_url=None,
)
if settings.environment == "local":
    app.add_middleware(
        TrustedHostMiddleware, allowed_hosts=["localhost", "127.0.0.1", "testserver"]
    )


@app.middleware("http")
async def protect(request: Request, call_next):
    password = settings.access_password.get_secret_value()
    if password:
        auth = b"Basic " + base64.b64encode(("forecast:" + password).encode())
        if not secrets.compare_digest(request.headers.get("Authorization", "").encode(), auth):
            return Response(
                status_code=401,
                headers={"WWW-Authenticate": 'Basic realm="Forecast", charset="UTF-8"'},
            )
    if request.method == "POST":
        if (
            request.headers.get("sec-fetch-site") == "cross-site"
            or request.headers.get("content-type", "").split(";")[0] != "application/json"
        ):
            return JSONResponse({"detail": "仅允许同源 JSON 请求"}, status_code=403)
    response = await call_next(request)
    response.headers["X-Content-Type-Options"] = "nosniff"
    response.headers["Referrer-Policy"] = "no-referrer"
    response.headers["Content-Security-Policy"] = (
        "default-src 'self'; img-src 'self' data: https://tile.openstreetmap.org; style-src 'self' 'unsafe-inline'; frame-ancestors 'none'; object-src 'none'; base-uri 'none'"
    )
    return response


app.include_router(api)
dist = ROOT / "web" / "dist"
if dist.exists():
    app.mount("/geo", StaticFiles(directory=dist / "geo", check_dir=False), name="geo")
    app.mount("/assets", StaticFiles(directory=dist / "assets"), name="assets")

    @app.get("/{page:path}", include_in_schema=False)
    def frontend(page: str):
        if page in {"sunrise.svg", "sunset.svg", "logo.svg"}:
            return FileResponse(dist / page)
        if page:
            raise HTTPException(404)
        return FileResponse(dist / "index.html", headers={"Cache-Control": "no-cache"})
