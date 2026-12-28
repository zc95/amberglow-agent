"""单轮模型调用。只处理模型输入和输出，不依赖 HTTP 或 SSE。"""

from dataclasses import dataclass
from time import perf_counter

from openai import APITimeoutError, AsyncOpenAI, OpenAIError

from app.core.config import settings


# 路由只需要这四个字段，不必了解 SDK 的 choices 和 usage 结构。
@dataclass(frozen=True)
class Reply:
    text: str
    model: str
    tokens: int | None
    elapsed_ms: int


class ModelError(Exception):
    """模型调用失败或回答不完整。只携带可以展示给用户的提示。"""


# 客户端由 lifespan 管理。每次调用只为当前问题组装一份消息。
async def generate_reply(client: AsyncOpenAI, question: str) -> Reply:
    started = perf_counter()
    try:
        result = await client.chat.completions.create(
            model=settings.deepseek_model,
            messages=[{"role": "user", "content": question.strip()}],
            max_tokens=1024,
        )
    # APITimeoutError 也属于 OpenAIError，先捕获它才能单独处理超时。
    except APITimeoutError as exc:
        raise TimeoutError from exc
    except OpenAIError as exc:
        raise ModelError("模型请求失败，请稍后重试。") from exc

    # 即使请求成功，模型也可能没有候选回答，或者因长度限制提前停止。
    choice = result.choices[0] if result.choices else None
    content = choice.message.content if choice and choice.message else None
    text = content.strip() if isinstance(content, str) else ""
    if not choice or choice.finish_reason != "stop" or not text:
        raise ModelError("模型未返回完整回答，请重试。")

    return Reply(
        text=text,
        model=result.model,
        tokens=result.usage.total_tokens if result.usage else None,
        elapsed_ms=round((perf_counter() - started) * 1000),
    )
