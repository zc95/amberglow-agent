"""组装应用与共享资源。API 先注册，只有配置 STATIC_DIR 时才托管 Web 构建产物。"""

from contextlib import asynccontextmanager, nullcontext

import httpx
from fastapi import FastAPI, HTTPException
from fastapi.responses import FileResponse
from fastapi.staticfiles import StaticFiles
from openai import AsyncOpenAI
from starlette.middleware.trustedhost import TrustedHostMiddleware

from app.api.middleware import protect
from app.api.router import router
from app.core.config import settings
from app.db.session import engine
from app.infrastructure import sky_cache


# 有密钥时创建异步模型客户端，缺少密钥时用空上下文让预报服务照常启动。
def model_client_context() -> AsyncOpenAI | nullcontext[None]:
    api_key = settings.deepseek_api_key.get_secret_value().strip()
    if not api_key:
        return nullcontext()

    return AsyncOpenAI(
        base_url=settings.deepseek_base_url,
        api_key=api_key,
        # 设置网络超时，关闭 SDK 自动重试。
        timeout=20,
        max_retries=0,
    )


# 应用启动时创建共享客户端，关闭时释放客户端和数据库连接池。
@asynccontextmanager
async def lifespan(app: FastAPI):
    try:
        async with (
            # 天气客户端单独管理气象数据源的配额和限流。
            httpx.AsyncClient(
                timeout=httpx.Timeout(10, connect=5),
                event_hooks={"request": [sky_cache.reserve], "response": [sky_cache.cooldown]},
            ) as client,
            model_client_context() as model_client,
        ):
            # 路由通过 request.app.state 复用客户端。此时还没有发送模型请求。
            app.state.client = client
            app.state.model_client = model_client
            yield
        # 服务关闭时退出 async with，两个客户端自动关闭。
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
