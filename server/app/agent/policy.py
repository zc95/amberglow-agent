"""每轮读取一份一致的助手策略。仅运维可修改文件，不从浏览器接收权限。"""

import json
import logging
from pathlib import Path
from threading import Lock
from typing import Annotated, Literal

import yaml
from pydantic import BaseModel, ConfigDict, Field, StringConstraints, ValidationError

from app.core.config import ROOT

log = logging.getLogger(__name__)
Text = Annotated[str, StringConstraints(strip_whitespace=True, min_length=1, max_length=160)]
TopicKey = Annotated[str, StringConstraints(pattern=r"^[a-z][a-z0-9_]{0,31}$")]


class Example(BaseModel):
    model_config = ConfigDict(extra="forbid", strict=True, frozen=True, str_strip_whitespace=True)
    topic: TopicKey
    label: str = Field(min_length=1, max_length=4)
    question: str = Field(min_length=1, max_length=40)
    grounded: bool = False
    direction: bool = False


class Policy(BaseModel):
    model_config = ConfigDict(extra="forbid", strict=True, frozen=True)
    mode: Literal["photography", "weather_only"]
    topics: dict[TopicKey, Text] = Field(max_length=20)
    allow_general_advice: bool
    exclude: list[Text] = Field(max_length=12)
    refusal: Text
    direction_lookup: bool
    model_tokens: int = Field(ge=96, le=512)

    examples: list[Example] = Field(default_factory=list, max_length=60)

    # 示例和实际问答共用同一份权限配置，未开启的能力不应出现在推荐问题里。
    # with_model：是否提供需要模型支持的提问示例。
    def suggestions(self, with_model: bool) -> list[dict[str, str]]:
        rows = []
        for item in self.examples:
            if item.topic == "weather":
                if not self.direction_lookup and item.direction:
                    continue
            elif not self.allows(item.topic) or not (
                item.grounded or (with_model and self.allow_general_advice)
            ):
                continue
            rows.append(item.model_dump(include={"topic", "question", "label"}, exclude_none=True))
        return rows

    # topic：待检查的摄影主题，可能未指定。
    def allows(self, topic: str | None) -> bool:
        return self.mode == "photography" and topic in self.topics


class Instructions(BaseModel):
    policy: Policy
    system: str = Field(min_length=1)
    router: str = Field(min_length=1)

    # ended：拍摄窗口是否已结束，用于区分回看和出发建议。
    # outside：问题是否超出当前场次能提供的数据范围。
    # practical：是否在询问摄影实操。
    def prompt(self, *, ended: bool, outside: bool, practical: bool) -> str:
        policy = self.policy
        rules = policy.model_dump(exclude={"model_tokens", "refusal", "examples"})
        if policy.mode == "weather_only":
            rules["topics"] = {}
        rules["direction_lookup"] = policy.direction_lookup and not ended and not outside
        parts = [
            self.system,
            self.router,
            "生效范围" + json.dumps(rules, ensure_ascii=False, separators=(",", ":")),
        ]
        if outside:
            parts.append(
                "所问场次没有可用预报。仅能给不依赖实时信息的摄影建议，否则选 unsupported。"
            )
        elif ended:
            parts.append("本场已结束，只回看预报，禁用 direction，不推断实况或建议出发。")
        if practical and policy.mode == "photography":
            parts.append(
                "新问题省略拍摄对象时，优先沿用上轮提问的主体和目标，在首句说明拍谁、怎么拍。先给一个起点，再解释何时调整。不要把假设当实况。"
            )
        return "\n".join(parts) + "\n"


class PolicyStore:
    # root：服务端配置和提示词文件所在的根目录。
    def __init__(self, root: Path):
        self.files = (
            root / "config/agent.yaml",
            root / "prompts/system.md",
            root / "prompts/router.md",
        )
        self._lock = Lock()
        self._version = self._signature()
        self._current = self._read()

    def _signature(self):
        return tuple(path.stat().st_mtime_ns if path.is_file() else None for path in self.files)

    def _read(self):
        config, system, router = (path.read_text(encoding="utf-8").strip() for path in self.files)
        return Instructions(
            policy=Policy.model_validate(yaml.safe_load(config)), system=system, router=router
        )

    def current(self) -> Instructions:
        with self._lock:
            version = self._signature()
            # 三个文件组成一个版本。整组读取成功才替换旧配置，失败后等下一次编辑再尝试。
            if self._version != version:
                try:
                    self._current = self._read()
                except (OSError, UnicodeError, yaml.YAMLError, ValidationError) as exc:
                    log.warning("agent_policy_reload_failed error=%s", type(exc).__name__)
                else:
                    log.info("agent_policy_reloaded mode=%s", self._current.policy.mode)
                self._version = version
            return self._current


store = PolicyStore(ROOT)
