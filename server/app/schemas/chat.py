"""拍摄助手的当前问题与历史问答，沿用前端已有的请求格式。"""

from datetime import date
from uuid import UUID

from pydantic import BaseModel, Field

from app.domain.astronomy import Period
from app.domain.forecast import WeatherModel


# 每次提问都带着当时的预报引用。一个快照只属于一个城市，但包含多个场次和模式。
class Question(BaseModel):
    snapshot_id: UUID
    day: date
    period: Period
    forecast_model: WeatherModel
    question: str = Field(min_length=1, max_length=100, pattern=r"\S")

    # 只比较场次信息，问题文字不参与匹配。
    @property
    def scene_key(self) -> tuple[UUID, date, Period, WeatherModel]:
        return self.snapshot_id, self.day, self.period, self.forecast_model


# 前端会将已完成的回答按换行符拼成字符串再发送。
class Turn(Question):
    answer: str = Field(min_length=1, max_length=2048, pattern=r"\S")


# 一轮包含一问一答。前端取最近三轮，后端也限制请求中允许的轮数。
class ChatRequest(Question):
    history: list[Turn] = Field(default_factory=list, max_length=3)
