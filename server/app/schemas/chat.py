"""客户端按快照和场次引用预报。历史问答供理解追问，气象读数仍由服务端读取。"""

from datetime import date
from uuid import UUID

from pydantic import BaseModel, ConfigDict, Field

from app.domain.astronomy import Period
from app.domain.forecast import WeatherModel

QUESTION_LIMIT = 100


class QuestionExample(BaseModel):
    topic: str
    label: str
    question: str


class Topic(BaseModel):
    model_config = ConfigDict(extra="forbid")
    day: date
    period: Period
    nearby_names: list[str] = Field(default_factory=list, max_length=4)


class Turn(BaseModel):
    model_config = ConfigDict(extra="forbid", str_strip_whitespace=True)
    # 兼容历史记录中超过当前提问上限的旧问题。
    question: str = Field(min_length=1, max_length=150)
    # 对每轮历史回答单独限长，防止绕过前端提交过大的上下文。
    answer: str = Field(min_length=1, max_length=2048)
    topic: Topic | None = None


class EventRef(BaseModel):
    model_config = ConfigDict(extra="forbid", str_strip_whitespace=True)
    # 快照确定预报批次，日期和早晚确定场次，模式决定助手解读哪套云量。
    snapshot_id: UUID
    day: date
    period: Period
    forecast_model: WeatherModel | None = None


class PriorTurn(EventRef, Turn):
    # 问题原文就在 answer 中。旧版浏览器没有这个标记，仍可按普通对话处理。
    clarification: bool = False


# 限定可记住的内容和长度。字段缺席表示没提及，显式 null 表示删除。
class ShootingMemory(BaseModel):
    model_config = ConfigDict(extra="forbid", str_strip_whitespace=True)
    equipment: str | None = Field(default=None, min_length=1, max_length=80)
    preference: str | None = Field(default=None, min_length=1, max_length=80)
    experience: str | None = Field(default=None, min_length=1, max_length=40)


# 摘要和原话分开传输，即使遗忘后没有近期原话，也能校验摘要所属的场次。
class MemoryRef(EventRef):
    facts: ShootingMemory


class Question(EventRef):
    memory: MemoryRef | None = None
    # 历史最多三轮，本轮问题不占用历史名额。
    history: list[PriorTurn] = Field(default_factory=list, max_length=3)
    question: str = Field(min_length=1, max_length=QUESTION_LIMIT)
