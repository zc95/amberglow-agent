"""地点目录使用行政区代码组织层级，只有可选择的记录才可用于查预报。"""

from pydantic import BaseModel


class Place(BaseModel):
    code: str
    key: str
    parent: str
    name: str
    short: str
    syllables: str
    lat: float
    lon: float
    selectable: bool


class BaseMap(BaseModel):
    land: list[list[list[list[float]]]]
    lakes: list[list[list[list[float]]]]
    rivers: list[list[list[float]]]
    boundaries: list[list[list[float]]]
