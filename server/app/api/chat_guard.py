"""检查问答请求大小，并跟踪请求直到 SSE 结束或断开。"""

import json

from starlette.exceptions import HTTPException
from starlette.requests import Request

from app.agent.harness import Trace, current, logger
from app.api.operations import chat_result
from app.api.visitors import visit_info
from app.db.operations import request_info

MAX_BODY = 16 * 1024


class ChatGuard:
    def __init__(self, app):
        self.app = app

    async def __call__(self, scope, receive, send):
        if scope["type"] != "http" or scope["method"] != "POST" or scope["path"] != "/api/chat":
            return await self.app(scope, receive, send)
        trace = Trace()
        if ctx := request_info.get():
            trace.request_id = ctx.rid
            ctx.kind = "chat"
            request = Request(scope)
            ctx.meta.update(
                visit_info(request, request.headers.get("x-ag-visit", ""), profile=False)
            )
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
            report = trace.report()
            chat_result(report)
            logger.info("chat %s", json.dumps(report, separators=(",", ":")))
