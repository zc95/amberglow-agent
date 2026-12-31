"""按批压缩即将离开窗口的用户原话。所有状态只属于当前请求。"""

import asyncio
import json
import unicodedata
from time import perf_counter

import httpx
from langchain.chat_models import BaseChatModel
from openai import OpenAIError

from app.agent.harness import BudgetExceeded, measure_model, record_usage
from app.agent.prompts import MEMORY_PROMPT
from app.schemas.chat import HISTORY_ROUNDS, ChatRequest, MemoryChange, ShootingFacts


def quoted(value: str, questions: list[str]) -> bool:
    """只允许来源于同一句用户原话的字段，容忍设备型号的大小写、全角和空格。"""

    def normalize(text):
        return "".join(unicodedata.normalize("NFKC", text).casefold().split())

    key = normalize(value)
    return bool(key) and any(key in normalize(q) for q in questions)


class ChatMemory:
    # 只接受当前场次的条件。和历史原文一样，客户端传来的信息不能当作系统指令。
    def __init__(self, body: ChatRequest):
        self.question = body.question
        saved = body.memory
        self.facts = saved.facts if saved and saved.scene_key == body.scene_key else ShootingFacts()
        self.history = [turn for turn in body.history if turn.scene_key == body.scene_key]
        self.profile = body.profile
        # 只返回本轮变更，未提及的字段不改，显式 null 表示删除。
        self.profile_patch: dict[str, str | None] = {}
        self.calls = 0
        self.tokens: int | None = 0
        self.elapsed_ms = 0
        self.updated = False
        # 新增偏好仍可接着追问，更新或遗忘才需要隔断旧对话。
        self.edited = False
        self.pending_forget: list[str] = []
        self.reset_history = False
        self.skip_turn = False

    def _update_profile(self, patch: dict[str, str | None]) -> None:
        self.profile = self.profile.model_copy(update=patch)
        self.profile_patch.update(patch)

    def edit_from_user(self, changes: MemoryChange) -> dict:
        # 不以模型输出、资料和旧历史作为主动写入的凭据。整批检查通过后才提交修改。
        fields = changes.model_dump(exclude={"profile"}, exclude_none=True)
        profile = changes.profile.model_dump(exclude_none=True)
        if any(not quoted(v, [self.question]) for v in (*fields.values(), *profile.values())):
            return {"error": "条件缺少本轮用户原文，未修改记忆。请用原文重试或请用户确认。"}
        provided = changes.model_dump(exclude={"profile"}, exclude_unset=True)
        provided.update(
            {f"profile.{k}": v for k, v in changes.profile.model_dump(exclude_unset=True).items()}
        )
        deletions = [k for k, v in provided.items() if v is None]
        if deletions:
            if len(deletions) != len(provided):
                return {"error": "请将更新和遗忘分成两次操作，本次未修改。"}
            self.edited = True
            self.pending_forget = deletions
            return {"pending_forget": deletions}
        return self.edit(changes)

    # 主动修改可以覆盖或删除已有偏好。普通的临时条件只写入本场。
    def edit(self, changes: MemoryChange) -> dict:
        patch = changes.model_dump(exclude_unset=True, exclude={"profile"})
        profile = changes.profile.model_dump(exclude_unset=True)
        if not patch and not profile:
            return {"error": "请指定要更新或忘记的拍摄条件。"}

        self.edited = True
        # 新增偏好不用丢掉这轮问答。覆盖时切断旧原话，避免以后从中提取旧值。
        reset_profile = any(
            value is None or getattr(self.profile, key) not in (None, value)
            for key, value in profile.items()
        )
        # 改口的本轮原话也可能包含旧值。首次补充或复述条件仍保存本轮问答。
        self.skip_turn = reset_profile or any(
            value is None or getattr(self.facts, key) not in (None, value)
            for key, value in patch.items()
        )
        for key, value in profile.items():
            if key not in ShootingFacts.model_fields:
                continue
            old = getattr(self.profile, key)
            # 删除长期条件也要清理本场同名字段。换常用器材时仍保留不同的临时器材。
            if value is None or (old and old == getattr(self.facts, key) and old != value):
                patch.setdefault(key, None)
        # 摘要可能用简称复述本场条件，甚至没有对应的结构化字段。
        # 遗忘或改口时舍弃旧摘要，不能依赖设备名逐字匹配。保留本轮明确提供的新摘要。
        reset_scene = any(
            key != "summary" and (value is None or value != getattr(self.facts, key))
            for key, value in patch.items()
        )
        # 旧摘要可能包含未结构化的设备信息。仅清理旧上下文，不丢掉新增条件后的回答。
        self.reset_history = self.skip_turn or (reset_scene and bool(self.facts.summary))
        if (
            (reset_profile or reset_scene)
            and self.facts.summary
            and patch.get("summary", self.facts.summary) == self.facts.summary
        ):
            patch["summary"] = None
        self._update_profile(profile)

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

        # model_copy 会把显式 null 写成 None。生成上下文和保存检查点时统一省略 None。
        self.facts = self.facts.model_copy(update=patch)
        # 旧问答里可能仍然写着原设备。当前工具循环和下一次提问都从新条件继续。
        if self.reset_history:
            self.history.clear()
        changes_by_key = {**patch, **{f"profile.{k}": v for k, v in profile.items()}}
        return {
            "updated": [key for key, value in changes_by_key.items() if value is not None],
            "forgotten": [key for key, value in changes_by_key.items() if value is None],
        }

    # 从最近的提取位置开始。例如第 4 轮压缩第 1～3 轮，第 7 轮只需处理第 4～6 轮。
    async def compress_if_needed(self, client: BaseChatModel, retained: int) -> None:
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
            async with (
                measure_model("memory", [MEMORY_PROMPT, payload], 256) as row,
                asyncio.timeout(5),
            ):
                result = await client.ainvoke(
                    [
                        {"role": "system", "content": MEMORY_PROMPT},
                        {"role": "user", "content": json.dumps(payload, ensure_ascii=False)},
                    ],
                    response_format={"type": "json_object"},
                    # 短摘要的输出预算只用于生成 JSON。
                    max_tokens=256,
                )
                record_usage(row, result.usage_metadata)
            if result.usage_metadata:
                self.tokens = result.usage_metadata["total_tokens"]
            if result.response_metadata.get("finish_reason") != "stop":
                return
            changes = MemoryChange.model_validate_json(result.text)
            # 历史可能早于另一个城市里的改口。压缩只能补空缺，不能覆盖或删除。
            self._update_profile(
                {
                    key: value
                    for key, value in changes.profile.model_dump(exclude_none=True).items()
                    if getattr(self.profile, key) is None and quoted(value, pending)
                }
            )
            # 合并已校验的新条件。即使本批没有值得记录的内容，也标记为已处理。
            self.facts = self.facts.model_copy(
                update={
                    key: value
                    for key, value in changes.model_dump(
                        exclude={"profile"}, exclude_none=True
                    ).items()
                    if key == "summary" or quoted(value, pending)
                }
            )
            self.updated = True
        except (
            BudgetExceeded,
            TimeoutError,
            OpenAIError,
            httpx.RequestError,
            ValueError,
        ):
            # 保留上次的有效摘要，主对话继续使用放得下的近期原话。
            return
        finally:
            self.elapsed_ms = round((perf_counter() - started) * 1000)
