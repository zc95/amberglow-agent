"""拍摄助手的当前问题与历史问答，浏览器仅发送本轮问题。"""

from datetime import date
from uuid import UUID

from pydantic import BaseModel, ConfigDict, Field

from app.domain.astronomy import Period
from app.domain.forecast import WeatherModel


# 问题、历史和记忆共用场次标识。一个快照只属于一个城市，但包含多个场次和模式。
class SceneRef(BaseModel):
    snapshot_id: UUID
    day: date
    period: Period
    forecast_model: WeatherModel

    # 只比较场次信息，问题文字不参与匹配。
    @property
    def scene_key(self) -> tuple[UUID, date, Period, WeatherModel]:
        return self.snapshot_id, self.day, self.period, self.forecast_model


# 服务端恢复的记忆和模型提取的结果都要校验，只保留短小的拍摄条件。
class ShootingFacts(BaseModel):
    model_config = ConfigDict(extra="forbid", str_strip_whitespace=True)

    equipment: str | None = Field(None, min_length=1, max_length=60)
    experience: str | None = Field(None, min_length=1, max_length=30)
    preference: str | None = Field(None, min_length=1, max_length=60)
    summary: str | None = Field(None, min_length=1, max_length=80)


# 只允许这五类跨场景信息。地点、预报和自由文本摘要留在本场。
class Profile(BaseModel):
    model_config = ConfigDict(extra="forbid", str_strip_whitespace=True)

    equipment: str | None = Field(None, min_length=1, max_length=60)
    experience: str | None = Field(None, min_length=1, max_length=30)
    preference: str | None = Field(None, min_length=1, max_length=60)
    habit: str | None = Field(None, min_length=1, max_length=60)
    response_style: str | None = Field(None, min_length=1, max_length=40)


# 延续原有工具的本场字段，允许一次同时表达「平时用相机，这次只带手机」。
class MemoryChange(ShootingFacts):
    profile: Profile = Field(default_factory=Profile)


class SceneMemory(SceneRef):
    facts: ShootingFacts


class Question(SceneRef):
    question: str = Field(min_length=1, max_length=100, pattern=r"\S")


# 历史只保存完成的回答。
class Turn(Question):
    answer: str = Field(min_length=1, max_length=2048, pattern=r"\S")
    # 本轮回答前是否已压缩更早的对话。本轮问题本身留给下一批处理。
    summarized_before: bool = False


# 一轮包含一问一答。后端仅保留最近三轮。
HISTORY_ROUNDS = 3


class ChatInput(Question):
    model_config = ConfigDict(extra="forbid")


class ChatRequest(Question):
    history: list[Turn] = Field(default_factory=list, max_length=HISTORY_ROUNDS)
    memory: SceneMemory | None = None
    profile: Profile = Field(default_factory=Profile)


class ForgetDecision(SceneRef):
    model_config = ConfigDict(extra="forbid")
    revision: UUID
    confirm: bool = Field(strict=True)
