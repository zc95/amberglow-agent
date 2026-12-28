"""拍摄助手的提问示例和多轮问答。"""

import json
from collections.abc import AsyncIterator
from contextlib import aclosing
from datetime import datetime

from fastapi import APIRouter, HTTPException, Request
from openai import AsyncOpenAI

from app.api.streaming import event_stream, sse
from app.core.config import ROOT
from app.db import snapshots
from app.domain.astronomy import TZ
from app.domain.forecast import VERSION
from app.domain.places import LABELS
from app.schemas.chat import ChatRequest
from app.services.chat import ModelError, Reply, stream_reply

router = APIRouter()

# 启动时读取固定题库，所有城市和场次共用。
_examples = json.loads((ROOT / "data/chat_examples.json").read_text(encoding="utf-8"))


# 一次返回全部示例，前端在本地换一批，无需再次请求。
@router.get("/chat/examples")
async def chat_examples() -> list[dict[str, str]]:
    return _examples


# 只核对页面选中的快照和场次，本节还不把天气读数放进模型消息。
async def validate_scene(body: ChatRequest) -> None:
    snap = await snapshots.by_id(str(body.snapshot_id))
    now = datetime.now(TZ)
    if (
        not snap
        or not snap.events
        or snap.city not in LABELS
        or snap.events[0].version != VERSION
        or snap.events[0].day != now.date()
    ):
        raise HTTPException(404, "预报已过期，请刷新预报。")

    # 模式已由 WeatherModel 限定。日期和早晚还要能在这份快照中找到。
    event = next((e for e in snap.events if e.day == body.day and e.period == body.period), None)
    if event is None or event.end <= now:
        raise HTTPException(422, "该场次不存在或已结束，请重新选择。")


# 页面按行渲染正文，展开详情时读取耗时、用量和处理步骤。
def answer_payload(reply: Reply) -> dict:
    return {
        "answer": reply.text.splitlines(),
        "mode": reply.model,
        "elapsed_ms": reply.elapsed_ms,
        "tokens": reply.tokens,
        "trace": [{"step": "生成回答", "detail": "", "ms": reply.elapsed_ms, "warning": False}],
        "steps": ["生成回答"],
        "card": None,
    }


# 把模型产出的文字和完整回答分别编码成前端已有的 delta、answer 事件。
async def answer_events(client: AsyncOpenAI, body: ChatRequest) -> AsyncIterator[str]:
    try:
        # 浏览器停止接收时，及时关闭内层生成器，让它退出模型流的 async with。
        async with aclosing(stream_reply(client, body)) as replies:
            async for item in replies:
                if isinstance(item, str):
                    yield sse({"delta": item})
                else:
                    yield sse(answer_payload(item))
    # 此时已发出 SSE 响应头，不能再改 HTTP 状态码。只通知失败，不发送最终回答。
    except TimeoutError:
        yield sse({"error": "模型响应超时，请重试。"})
    except ModelError as exc:
        yield sse({"error": str(exc)})


# 路由负责接收提问，把模型调用结果转换成 HTTP 响应。
@router.post("/chat")
async def chat(body: ChatRequest, request: Request):
    client = request.app.state.model_client
    if client is None:
        raise HTTPException(503, "拍摄助手尚未配置模型密钥。")

    # 开始推流前完成校验，无效场次不请求模型。
    await validate_scene(body)
    return event_stream(answer_events(client, body))
