"""预报和助手共用单行 JSON 事件格式，以空行分隔事件并关闭代理缓冲。"""

import json
from collections.abc import AsyncIterator

from fastapi.responses import StreamingResponse


# payload：单个进度、结果或错误事件的字段。
def sse(payload: dict) -> str:
    # SSE 用空行分隔事件。一次网络读取可能只拿到半条，也可能同时拿到多条。
    return f"data: {json.dumps(payload, ensure_ascii=False)}\n\n"


# events：逐个产出已编码 SSE 消息的异步迭代器。
def event_stream(events: AsyncIterator[str]) -> StreamingResponse:
    return StreamingResponse(
        events,
        media_type="text/event-stream",
        headers={"X-Accel-Buffering": "no", "Cache-Control": "no-store"},
    )
