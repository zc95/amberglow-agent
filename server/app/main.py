"""组装应用与共享资源。API 先注册，只有配置 STATIC_DIR 时才托管 Web 构建产物。"""

from contextlib import AsyncExitStack, asynccontextmanager

import httpx
from fastapi import FastAPI, HTTPException
from fastapi.responses import FileResponse
from fastapi.staticfiles import StaticFiles
from langchain_deepseek import ChatDeepSeek
from starlette.middleware.trustedhost import TrustedHostMiddleware

from app.agent.context import MAX_OUTPUT_TOKENS
from app.api.chat_guard import ChatGuard
from app.api.middleware import protect
from app.api.operations import Observe, WeatherClient
from app.api.router import router
from app.core.config import settings
from app.db.checkpoints import agent_pool
from app.db.operations import collector
from app.db.session import engine
from app.infrastructure import sky_cache


# 每个 Worker 启动时进入一次 lifespan，退出时释放客户端和数据库连接池。
@asynccontextmanager
async def lifespan(app: FastAPI):
    try:
        async with AsyncExitStack() as resources:
            weather = WeatherClient(
                timeout=httpx.Timeout(10, connect=5),
                event_hooks={"request": [sky_cache.reserve], "response": [sky_cache.cooldown]},
            )
            app.state.client = await resources.enter_async_context(weather)

            # 每个进程共享模型及连接池。没有密钥时只提供天气和地图。
            app.state.agent_pool = await resources.enter_async_context(agent_pool())
            await resources.enter_async_context(collector(app.state.agent_pool))
            app.state.chat_model = None
            api_key = settings.deepseek_api_key.get_secret_value().strip()
            if api_key:
                model = ChatDeepSeek(
                    model=settings.deepseek_model,
                    api_key=api_key,
                    base_url=str(settings.deepseek_base_url),
                    max_retries=0,
                    timeout=30,
                    temperature=0.2,
                    max_tokens=MAX_OUTPUT_TOKENS,
                    extra_body={"thinking": {"type": "disabled"}},
                    stream_usage=True,
                )
                # 适配器同时创建同步与异步客户端，退出时一起释放。
                resources.enter_context(model.root_client)
                await resources.enter_async_context(model.root_async_client)
                app.state.chat_model = model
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


app.add_middleware(ChatGuard)
app.middleware("http")(protect)
app.add_middleware(Observe)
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
