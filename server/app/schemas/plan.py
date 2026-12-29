"""拍摄计划的公开输入。归属、天气和状态只由服务端提供。"""

from datetime import date
from typing import Literal
from uuid import UUID

from pydantic import BaseModel, ConfigDict, Field, model_validator

from app.domain.astronomy import Period
from app.domain.forecast import WeatherModel


class Conditions(BaseModel):
    model_config = ConfigDict(extra="forbid", str_strip_whitespace=True)
    day: date = Field(description="拍摄日期 YYYY-MM-DD，未指定时沿用页面")
    period: Period = Field(description="日出 morning 或日落 evening")
    forecast_model: WeatherModel
    subject: str | None = Field(None, min_length=1, max_length=60, description="拍摄主题，未知留空")
    equipment: str | None = Field(
        None, min_length=1, max_length=60, description="用户指定的本次设备"
    )


class NewPlan(Conditions):
    operation_id: UUID
    snapshot_id: UUID


class Changes(BaseModel):
    model_config = ConfigDict(extra="forbid", str_strip_whitespace=True)
    day: date | None = None
    period: Period | None = None
    forecast_model: WeatherModel | None = None
    subject: str | None = Field(None, min_length=1, max_length=60)
    equipment: str | None = Field(None, min_length=1, max_length=60)


class Decision(BaseModel):
    model_config = ConfigDict(extra="forbid")
    operation_id: UUID
    version: int = Field(ge=1, strict=True)
    action: Literal["modify", "confirm", "cancel"]
    changes: Changes | None = None

    @model_validator(mode="after")
    def check_changes(self):
        if self.action == "modify":
            if not self.changes or not self.changes.model_fields_set:
                raise ValueError("请提供需要修改的拍摄条件")
            for key in self.changes.model_fields_set:
                if key != "equipment" and getattr(self.changes, key) is None:
                    raise ValueError("仅支持清空设备")
        elif self.changes is not None:
            raise ValueError("仅修改操作可以携带条件")
        return self


class Advice(BaseModel):
    model_config = ConfigDict(extra="forbid", str_strip_whitespace=True)
    technique: str = Field(min_length=1, max_length=240)
    alternative: str = Field(min_length=1, max_length=160)
