"""单轮模型调用。只处理模型输入和输出，不依赖 HTTP 或 SSE。"""

from collections.abc import AsyncIterator
from dataclasses import dataclass
from json import JSONDecodeError
from time import perf_counter

from openai import APITimeoutError, AsyncOpenAI, OpenAIError

from app.core.config import settings

# 系统提示词由后端统一维护。把固定规则和每次变化的用户问题分开。
SYSTEM_PROMPT = """你是风光摄影助手，帮助用户判断拍摄条件、选择机位和调整拍摄参数。
用中文先说结论。简单问题用两三句话回答，用户要求展开时再详细解释。
判断具体场次的朝霞或晚霞时，只引用已提供的天气数据，保留预报的不确定性。
缺少当地预报时，简短说明暂时无法判断，再给一条现场观察建议。"""


# 路由只需要这四个字段，不必了解 SDK 的 choices 和 usage 结构。
@dataclass(frozen=True)
class Reply:
    text: str
    model: str
    tokens: int | None
    elapsed_ms: int


class ModelError(Exception):
    """模型调用失败或回答不完整。只携带可以展示给用户的提示。"""


# 生成中逐段产出新增文字，正常结束后再产出一次带用量和耗时的完整回答。
async def stream_reply(client: AsyncOpenAI, question: str) -> AsyncIterator[str | Reply]:
    started = perf_counter()
    parts: list[str] = []
    tokens = None
    finish_reason = None
    model = settings.deepseek_model
    try:
        stream = await client.chat.completions.create(
            model=model,
            messages=[
                {"role": "system", "content": SYSTEM_PROMPT},
                {"role": "user", "content": question.strip()},
            ],
            max_tokens=1024,
            stream=True,
            stream_options={"include_usage": True},
        )
        # 正常读完、报错或请求被取消时，退出上下文会关闭本次流，保留共享客户端。
        async with stream:
            async for chunk in stream:
                # 用量可能单独出现在最后一块，此时 choices 为空。先记用量再读正文。
                if chunk.usage:
                    tokens = chunk.usage.total_tokens
                if not chunk.choices:
                    continue

                choice = chunk.choices[0]
                model = chunk.model or model
                finish_reason = choice.finish_reason or finish_reason
                # delta.content 只有本次新增的文字。保留空格和换行，避免破坏 Markdown。
                text = choice.delta.content if choice.delta else None
                if text:
                    parts.append(text)
                    yield text
    # APITimeoutError 也属于 OpenAIError，先捕获它才能单独处理超时。
    except APITimeoutError as exc:
        raise TimeoutError from exc
    except (OpenAIError, JSONDecodeError) as exc:
        raise ModelError("模型请求失败，请稍后重试。") from exc

    # 流关闭也可能是中途断线。只有正常结束且正文非空，才允许前端保存。
    text = "".join(parts)
    if finish_reason != "stop" or not text.strip():
        raise ModelError("模型未返回完整回答，请重试。")

    yield Reply(
        text=text,
        model=model,
        tokens=tokens,
        elapsed_ms=round((perf_counter() - started) * 1000),
    )
