"""组装多轮对话并调用模型，不依赖 HTTP 或 SSE。"""

from collections.abc import AsyncIterator
from dataclasses import dataclass
from json import JSONDecodeError
from math import ceil
from time import perf_counter

from openai import APITimeoutError, AsyncOpenAI, OpenAIError
from openai.types.chat import ChatCompletionMessageParam

from app.core.config import settings
from app.schemas.chat import ChatRequest, Turn

# 单次请求的应用预算。预留输出和消息格式、工具等开销，剩余空间再分给输入文本。
TOKEN_BUDGET = 4096
MAX_OUTPUT_TOKENS = 1024
RESERVED_TOKENS = 512

# 系统提示词由后端统一维护。把固定规则和每次变化的用户问题分开。
SYSTEM_PROMPT = """你是风光摄影助手，帮助用户判断拍摄条件、选择机位和调整拍摄参数。
用中文先说结论。简单问题用两三句话回答，用户要求展开时再详细解释。
结合历史问答理解追问。历史回答只作对话背景，不能当作已核实的天气数据。
如果用户追问的选项已不在对话中，先请用户补充选项，不猜测其内容。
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


# 请求前粗估中英文文本长度。按 3 个 ASCII 字符或 1 个其他字符计 1 Token。
# 这只是裁剪历史的参考，实际用量以模型返回的 usage 为准。
def estimate_tokens(text: str) -> int:
    ascii_count = sum(char.isascii() for char in text)
    return ceil(ascii_count / 3) + (len(text) - ascii_count)


# 系统规则和本轮问题始终保留。历史从新到旧选，放不下时停止，避免跨过一轮接错话。
def select_history(body: ChatRequest) -> list[Turn]:
    remaining = TOKEN_BUDGET - MAX_OUTPUT_TOKENS - RESERVED_TOKENS
    remaining -= estimate_tokens(SYSTEM_PROMPT) + estimate_tokens(body.question)

    selected = []
    for turn in reversed(body.history):
        if turn.scene_key != body.scene_key:
            continue
        cost = estimate_tokens(turn.question) + estimate_tokens(turn.answer)
        if cost > remaining:
            break
        selected.append(turn)
        remaining -= cost

    # 模型仍按原来的先后顺序阅读问答。
    return selected[::-1]


# 每个请求单独构建消息列表。角色由后端指定，不接受浏览器自定义的系统消息。
def build_messages(body: ChatRequest) -> list[ChatCompletionMessageParam]:
    messages: list[ChatCompletionMessageParam] = [{"role": "system", "content": SYSTEM_PROMPT}]

    for turn in select_history(body):
        messages.append({"role": "user", "content": turn.question.strip()})
        messages.append({"role": "assistant", "content": turn.answer})

    # 当前问题还没有回答，单独放在最后。
    messages.append({"role": "user", "content": body.question.strip()})
    return messages


# 生成中逐段产出新增文字，正常结束后再产出一次带用量和耗时的完整回答。
async def stream_reply(client: AsyncOpenAI, body: ChatRequest) -> AsyncIterator[str | Reply]:
    started = perf_counter()
    parts: list[str] = []
    tokens = None
    finish_reason = None
    model = settings.deepseek_model
    try:
        stream = await client.chat.completions.create(
            model=model,
            messages=build_messages(body),
            max_tokens=MAX_OUTPUT_TOKENS,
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
