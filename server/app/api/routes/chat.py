"""拍摄助手的提问示例和单轮问答。"""

import json
import os
from time import perf_counter

from dotenv import load_dotenv
from fastapi import APIRouter, HTTPException
from openai import AsyncOpenAI, OpenAIError
from pydantic import BaseModel, Field

from app.api.streaming import event_stream, sse
from app.core.config import ROOT

router = APIRouter()

# 先沿用项目根目录的 .env，已有的系统环境变量优先。密钥只在服务端使用。
load_dotenv(ROOT.parent / ".env")

# 启动时读取固定题库，所有城市和场次共用。
_examples = json.loads((ROOT / "data/chat_examples.json").read_text(encoding="utf-8"))


# 一次返回全部示例，前端在本地换一批，无需再次请求。
@router.get("/chat/examples")
async def chat_examples() -> list[dict[str, str]]:
    return _examples


# 单轮问答只读取 question。Pydantic 默认忽略前端附带的快照和历史等其他字段。
class Question(BaseModel):
    question: str = Field(min_length=1, max_length=100, pattern=r"\S")


# 一次请求只把本轮问题发给模型，等完整回答生成后再交给页面。
@router.post("/chat")
async def chat(body: Question):
    api_key = os.getenv("DEEPSEEK_API_KEY")
    if not api_key:
        raise HTTPException(503, "拍摄助手尚未配置模型密钥。")

    started = perf_counter()
    try:
        # async with 在本轮结束时关闭客户端，调用失败也会释放连接。
        async with AsyncOpenAI(
            api_key=api_key,
            base_url=os.getenv("DEEPSEEK_BASE_URL", "https://api.deepseek.com"),
            timeout=30,
            max_retries=0,
        ) as client:
            # SDK 默认等待完整回答。messages 里只有一条用户消息。
            result = await client.chat.completions.create(
                model=os.getenv("DEEPSEEK_MODEL", "deepseek-flash"),
                messages=[{"role": "user", "content": body.question.strip()}],
                max_tokens=1024,
            )
    except OpenAIError as exc:
        raise HTTPException(502, "模型请求失败，请稍后重试。") from exc

    # 只保存正常结束且有正文的回答，避免把空消息或截断内容写进浏览器历史。
    choice = result.choices[0] if result.choices else None
    if not choice or choice.finish_reason != "stop" or not (choice.message.content or "").strip():
        raise HTTPException(502, "模型未返回完整回答，请重试。")

    elapsed = round((perf_counter() - started) * 1000)
    # 页面按行渲染 answer，展开详情时读取耗时、用量和处理步骤。
    answer = {
        "answer": choice.message.content.strip().splitlines(),
        "mode": result.model,
        "elapsed_ms": elapsed,
        "tokens": result.usage.total_tokens if result.usage else None,
        "trace": [{"step": "生成回答", "detail": "", "ms": elapsed, "warning": False}],
        "steps": ["生成回答"],
        "card": None,
    }

    # 复用前端已有的 SSE 协议。本节只发送一条最终事件，不逐字推送。
    async def stream():
        yield sse(answer)

    return event_stream(stream())
