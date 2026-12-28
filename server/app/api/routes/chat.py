"""拍摄助手的提问示例和单轮问答。"""

import json
from collections.abc import AsyncIterator
from contextlib import aclosing

from fastapi import APIRouter, HTTPException, Request
from openai import AsyncOpenAI
from pydantic import BaseModel, Field

from app.api.streaming import event_stream, sse
from app.core.config import ROOT
from app.services.chat import ModelError, Reply, stream_reply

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
async def answer_events(client: AsyncOpenAI, question: str) -> AsyncIterator[str]:
    try:
        # 浏览器停止接收时，及时关闭内层生成器，让它退出模型流的 async with。
        async with aclosing(stream_reply(client, question)) as replies:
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
async def chat(body: Question, request: Request):
    client = request.app.state.model_client
    if client is None:
        raise HTTPException(503, "拍摄助手尚未配置模型密钥。")

    # 入参和密钥检查通过就开始推流，让页面可以在生成过程中停止请求。
    return event_stream(answer_events(client, body.question))
