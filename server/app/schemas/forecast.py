"""校验地点标识。普通预报和流式评估的最终事件使用相同的响应结构。"""

from typing import Annotated, Literal

from pydantic import AfterValidator, BaseModel, Field

from app.domain.forecast import Snapshot
from app.domain.places import city_key

# 把地点归一化放在参数校验阶段，普通查询和流式查询便能共用同一个缓存键。
City = Annotated[str, AfterValidator(city_key)]


class Summary(BaseModel):
    snapshot: Snapshot
    examples: list[dict[str, str]] = Field(default_factory=list)
    # cache 表示仍可复用，stale 表示更新失败而临时沿用，unavailable 表示没有可用气象数据。
    status: Literal["live", "cache", "stale", "unavailable"]
