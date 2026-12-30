"""位于认证之后、解析正文之前。并发槽直到 SSE 结束或断开才释放。"""

import json
from collections import deque
from time import monotonic

from starlette.exceptions import HTTPException
from starlette.responses import JSONResponse

from app.agent.harness import Trace, current, logger
from app.core.config import settings

MAX_BODY = 16 * 1024


class ChatGuard:
    def __init__(self, app):
        self.app = app
        self.starts = deque()
        self.active = 0

    async def __call__(self, scope, receive, send):
        if scope["type"] != "http" or scope["method"] != "POST" or scope["path"] != "/api/chat":
            return await self.app(scope, receive, send)
        trace = Trace()
        now = monotonic()
        while self.starts and now - self.starts[0] >= 60:
            self.starts.popleft()
        if self.active >= settings.chat_concurrent or len(self.starts) >= settings.chat_per_minute:
            trace.status = "busy" if self.active >= settings.chat_concurrent else "rate_limit"
            logger.info("chat %s", json.dumps(trace.report()))
            retry = 1 if trace.status == "busy" else max(1, int(61 - now + self.starts[0]))
            return await JSONResponse(
                {"detail": "助手繁忙或请求过于频繁，请稍后重试。"},
                429,
                headers={"Retry-After": str(retry), "X-Request-ID": trace.request_id},
            )(scope, receive, send)
        self.active += 1
        self.starts.append(now)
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
                if message["status"] >= 400:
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
