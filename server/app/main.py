"""组装应用与共享资源。API 先注册，只有配置 STATIC_DIR 时才托管 Web 构建产物。"""

import asyncio
from collections import deque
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
from app.rag.knowledge import index


# app：当前 FastAPI 实例，负责托管共享资源。
@asynccontextmanager
async def lifespan(app: FastAPI):
    # 索引首次加载需要 CPU 推理，启动完成前先放到工作线程预热。
    await asyncio.to_thread(index)
    app.state.calls = deque()
    # 整个应用共用连接池，退出 lifespan 时再统一关闭连接。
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


app.middleware("http")(protect)
app.include_router(router)
if settings.static_dir is not None:
    dist = settings.static_dir
    app.mount("/assets", StaticFiles(directory=dist / "assets"), name="assets")

    # page：浏览器请求的前端路径。
    @app.get("/{page:path}", include_in_schema=False)
    def web_page(page: str):
        if page in {"sunrise.svg", "sunset.svg", "logo.svg"}:
            return FileResponse(dist / page)
        if page:
            raise HTTPException(404)
        return FileResponse(dist / "index.html", headers={"Cache-Control": "no-cache"})
