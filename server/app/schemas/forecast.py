"""校验地点标识和预报流的最终事件。"""

from typing import Annotated, Literal

from pydantic import AfterValidator, BaseModel

from app.domain.forecast import Snapshot
from app.domain.places import city_key

# 把地点归一化放在参数校验阶段，普通查询和流式查询便能共用同一个缓存键。
City = Annotated[str, AfterValidator(city_key)]


class Summary(BaseModel):
    snapshot: Snapshot
    # cache 表示仍可复用，stale 表示更新失败而临时沿用，unavailable 表示无可用云量，近地天气可能仍有效。
    status: Literal["live", "cache", "stale", "unavailable"]
