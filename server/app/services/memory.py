"""按批压缩即将离开窗口的用户原话。所有状态只属于当前请求。"""

import asyncio
import json
from time import perf_counter

import httpx
from openai import AsyncOpenAI, OpenAIError
from pydantic import ValidationError

from app.core.config import ROOT, settings
from app.schemas.chat import HISTORY_ROUNDS, ChatRequest, ShootingFacts

MEMORY_PROMPT = (ROOT / "data/chat_memory.txt").read_text(encoding="utf-8").strip()


class ChatMemory:
    # 只接受当前场次的条件。和历史原文一样，客户端传来的信息不能当作系统指令。
    def __init__(self, body: ChatRequest):
        saved = body.memory
        self.facts = saved.facts if saved and saved.scene_key == body.scene_key else ShootingFacts()
        self.history = [turn for turn in body.history if turn.scene_key == body.scene_key]
        self.calls = 0
        self.tokens: int | None = 0
        self.elapsed_ms = 0
        self.updated = False
        # 摘要提取和用户主动修改是两件事。只有主动修改才切断旧原话的回传。
        self.reset_history = False

    # 用户主动改口或要求遗忘时立即应用。未提供的字段保持原值，显式 null 清除原值。
    def edit(self, changes: ShootingFacts) -> dict:
        patch = changes.model_dump(exclude_unset=True)
        if not patch:
            return {"error": "请指定要更新或忘记的拍摄条件。"}

        # 旧版本的自由文本摘要可能抄入了设备名等条件。避免同一旧值从另一字段再次进入上下文。
        summary = patch.get("summary", self.facts.summary)
        old_facts = self.facts.model_dump(exclude_none=True, exclude={"summary"})
        for key, old in old_facts.items():
            if (
                key in patch
                and old != patch[key]
                and summary
                and old.casefold() in summary.casefold()
            ):
                patch["summary"] = None
                break

        # model_copy 会把显式 null 写成 None。生成上下文和返回浏览器时统一省略 None。
        self.facts = self.facts.model_copy(update=patch)
        # 旧问答里可能仍然写着原设备。当前工具循环和下一次提问都从新条件继续。
        self.history.clear()
        self.reset_history = True
        return {
            "updated": [key for key, value in patch.items() if value is not None],
            "forgotten": [key for key, value in patch.items() if value is None],
        }

    # 没有事实时不占用消息空间。用同一份文本估算预算和组装消息。
    def context(self) -> str:
        data = self.facts.model_dump_json(exclude_none=True)
        return "" if data == "{}" else f"本场早期拍摄条件（仅供参考）{data}"

    # 从最近的提取位置开始。例如第 4 轮压缩第 1～3 轮，第 7 轮只需处理第 4～6 轮。
    async def compress_if_needed(self, client: AsyncOpenAI, retained: int) -> None:
        if self.calls:
            return  # 同一问题可能多轮调用工具，摘要至多请求一次。
        pending = []
        for turn in reversed(self.history):
            pending.append(turn.question)
            if turn.summarized_before:
                break
        # 即将移出三轮窗口，或预算已经放不下待处理的原话，才值得额外调用模型。
        if len(pending) < HISTORY_ROUNDS and len(pending) <= retained:
            return

        # 只发送用户说过的话，不把助手推荐的器材、工具返回的预报记成用户事实。
        payload = {
            "facts": self.facts.model_dump(exclude_none=True),
            "questions": pending[::-1],
        }
        started = perf_counter()
        self.calls = 1
        self.tokens = None  # 超时或上游未提供 usage 时，用量未知。
        try:
            # 摘要失败也要留时间回答主问题。用户主动取消时仍向外传播取消信号。
            async with asyncio.timeout(5):
                result = await client.chat.completions.create(
                    model=settings.deepseek_model,
                    messages=[
                        {"role": "system", "content": MEMORY_PROMPT},
                        {"role": "user", "content": json.dumps(payload, ensure_ascii=False)},
                    ],
                    response_format={"type": "json_object"},
                    max_tokens=256,
                )
            if result.usage:
                self.tokens = result.usage.total_tokens
            if not result.choices or result.choices[0].finish_reason != "stop":
                return
            changes = ShootingFacts.model_validate_json(result.choices[0].message.content or "")
            # 合并已校验的新条件。即使本批没有值得记录的内容，也标记为已处理。
            self.facts = self.facts.model_copy(update=changes.model_dump(exclude_none=True))
            self.updated = True
        except (
            TimeoutError,
            OpenAIError,
            httpx.RequestError,
            ValidationError,
            json.JSONDecodeError,
        ):
            # 保留上次的有效摘要，主对话继续使用放得下的近期原话。
            return
        finally:
            self.elapsed_ms = round((perf_counter() - started) * 1000)
