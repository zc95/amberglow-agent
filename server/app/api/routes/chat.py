"""拍摄助手的提问示例和单轮问答。"""

import json
from collections.abc import AsyncIterator

from fastapi import APIRouter, HTTPException, Request
from pydantic import BaseModel, Field

from app.api.streaming import event_stream, sse
from app.core.config import ROOT
from app.services.chat import ModelError, Reply, generate_reply

router = APIRouter()

# 启动时读取固定题库，所有城市和场次共用。
_examples = json.loads((ROOT / "data/chat_examples.json").read_text(encoding="utf-8"))


# 一次返回全部示例，前端在本地换一批，无需再次请求。
@router.get("/chat/examples")
async def chat_examples() -> list[dict[str, str]]:
    return _examples


# 单轮问答只读取 question。Pydantic 默认忽略前端附带的快照和历史等其他字段。
class Question(BaseModel):
    question: str = Field(min_length=1, max_length=100, pattern=r"\S")


# 页面按行渲染正文，展开详情时读取耗时、用量和处理步骤。
async def answer_events(reply: Reply) -> AsyncIterator[str]:
    answer = {
        "answer": reply.text.splitlines(),
        "mode": reply.model,
        "elapsed_ms": reply.elapsed_ms,
        "tokens": reply.tokens,
        "trace": [{"step": "生成回答", "detail": "", "ms": reply.elapsed_ms, "warning": False}],
        "steps": ["生成回答"],
        "card": None,
    }
    # 复用现有 SSE 协议。这里只产出一条完整回答事件。
    yield sse(answer)


# 路由负责接收提问，把模型调用结果转换成 HTTP 响应。
@router.post("/chat")
async def chat(body: Question, request: Request):
    client = request.app.state.model_client
    if client is None:
        raise HTTPException(503, "拍摄助手尚未配置模型密钥。")

    # 在发送 SSE 响应头之前等待模型。这样失败时还能返回正确的 HTTP 状态码。
    try:
        reply = await generate_reply(client, body.question)
    except TimeoutError as exc:
        raise HTTPException(504, "模型响应超时，请重试。") from exc
    except ModelError as exc:
        raise HTTPException(502, str(exc)) from exc

    return event_stream(answer_events(reply))
