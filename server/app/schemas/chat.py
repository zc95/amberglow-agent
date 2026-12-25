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
    # 已保存的旧对话可能超过新的提问上限，只有缩短的摘要会进入模型。
    question: str = Field(min_length=1, max_length=150)
    answer: str = Field(min_length=1, max_length=600)
    topic: Topic | None = None


class EventRef(BaseModel):
    model_config = ConfigDict(extra="forbid", str_strip_whitespace=True)
    # 快照确定预报批次，日期和早晚确定场次，模式决定助手解读哪套云量。
    snapshot_id: UUID
    day: date
    period: Period
    forecast_model: WeatherModel | None = None


class PriorTurn(EventRef, Turn):
    pass


class Question(EventRef):
    history: list[PriorTurn] = Field(default_factory=list, max_length=3)
    question: str = Field(min_length=1, max_length=QUESTION_LIMIT)
