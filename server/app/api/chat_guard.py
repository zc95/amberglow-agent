"""解析正文前检查请求大小和并发。并发槽直到 SSE 结束或断开才释放。"""

import json

from starlette.exceptions import HTTPException
from starlette.responses import JSONResponse

from app.agent.harness import Trace, current, logger
from app.core.config import settings

MAX_BODY = 16 * 1024


class ChatGuard:
    def __init__(self, app):
        self.app = app
        self.active = 0

    async def __call__(self, scope, receive, send):
        if scope["type"] != "http" or scope["method"] != "POST" or scope["path"] != "/api/chat":
            return await self.app(scope, receive, send)
        trace = Trace()
        if self.active >= settings.chat_concurrent:
            trace.status = "busy"
            logger.info("chat %s", json.dumps(trace.report()))
            return await JSONResponse(
                {"detail": "当前提问人数较多，请稍后重试。"},
                429,
                headers={"Retry-After": "1", "X-Request-ID": trace.request_id},
            )(scope, receive, send)
        self.active += 1
        token = current.set(trace)
        size = 0

        async def limited():
            nonlocal size
            message = await receive()
            size += len(message.get("body", b""))
            if size > MAX_BODY:
                raise HTTPException(413, "请求过大，请缩短问题。")
            return message

        async def forward(message):
            if message["type"] == "http.response.start":
                message.setdefault("headers", []).append(
                    (b"x-request-id", trace.request_id.encode())
                )
                if message["status"] == 429:
                    trace.status = "visitor_daily"
                elif message["status"] >= 400:
                    trace.status = f"http_{message['status']}"
            await send(message)

        try:
            await self.app(scope, limited, forward)
        except Exception:
            trace.status = "error"
            raise
        finally:
            current.reset(token)
            self.active -= 1
            logger.info("chat %s", json.dumps(trace.report(), separators=(",", ":")))
