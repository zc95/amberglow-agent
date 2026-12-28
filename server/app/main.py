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


# 每个 Worker 启动时进入一次 lifespan，退出时释放客户端和数据库连接池。
@asynccontextmanager
async def lifespan(app: FastAPI):
    try:
        async with httpx.AsyncClient(
            timeout=httpx.Timeout(10, connect=5),
            event_hooks={"request": [sky_cache.reserve], "response": [sky_cache.cooldown]},
        ) as client:
            app.state.client = client

            # 模型和天气使用独立的连接池，模型请求不走天气服务的额度统计。
            api_key = settings.deepseek_api_key.get_secret_value().strip()
            model_context = (
                AsyncOpenAI(
                    api_key=api_key,
                    base_url=str(settings.deepseek_base_url),
                    timeout=30,
                    max_retries=0,
                )
                if api_key
                else nullcontext(None)
            )
            # 没有密钥时，nullcontext 只返回 None，不创建客户端，天气仍可用。
            async with model_context as model_client:
                app.state.model_client = model_client
                # 到这里启动完成。应用关闭时从 yield 恢复，依次退出两层 async with。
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
