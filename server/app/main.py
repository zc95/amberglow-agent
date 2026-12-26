"""组装应用与共享资源。API 先注册，只有配置 STATIC_DIR 时才托管 Web 构建产物。"""

from contextlib import asynccontextmanager

import httpx
from fastapi import FastAPI, HTTPException
from fastapi.responses import FileResponse
from fastapi.staticfiles import StaticFiles
from starlette.middleware.trustedhost import TrustedHostMiddleware

from app.api.middleware import protect
from app.api.router import router
from app.core.config import settings
from app.db.session import engine
from app.infrastructure import sky_cache


# 天气接口复用 HTTP 客户端，应用关闭时释放客户端和数据库连接池。
@asynccontextmanager
async def lifespan(app: FastAPI):
    try:
        async with httpx.AsyncClient(
            timeout=httpx.Timeout(10, connect=5),
            event_hooks={"request": [sky_cache.reserve], "response": [sky_cache.cooldown]},
        ) as client:
            app.state.client = client
            yield
    finally:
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


app.middleware("http")(protect)
app.include_router(router)
if settings.static_dir is not None:
    dist = settings.static_dir
    app.mount("/assets", StaticFiles(directory=dist / "assets"), name="assets")

    # 根据浏览器请求的路径返回首页或日出、日落图标，其他路径返回 404。
    @app.get("/{page:path}", include_in_schema=False)
    def web_page(page: str):
        if page in {"sunrise.svg", "sunset.svg", "logo.svg"}:
            return FileResponse(dist / page)
        if page:
            raise HTTPException(404)
        return FileResponse(dist / "index.html", headers={"Cache-Control": "no-cache"})
