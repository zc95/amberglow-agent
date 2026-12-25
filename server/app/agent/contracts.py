"""约束模型可提出的动作及图节点间的状态。模型输出必须通过结构和业务策略校验。"""

import json
import re
from typing import Literal, TypedDict

import httpx
from pydantic import BaseModel, ConfigDict, Field

from app.agent.memory import Turn
from app.agent.policy import Policy
from app.domain.forecast import Event

PARTICLES = re.compile(r"pm\s*(?:2[.．]?5|二点五)|细颗粒物|空气质量|雾霾|霾", re.I)
Tool = Literal[
    "provenance",
    "nearby",
    "surface",
    "forecast",
    "direction",
    "wind",
    "time",
    "knowledge",
    "shooting",
    "unsupported",
]
NAMES = {
    "provenance": "核对预报来源与局限",
    "nearby": "查询周边城市霞光",
    "forecast": "核对两套预报",
    "surface": "核对近地天气",
    "direction": "补查太阳方向云层",
    "time": "计算拍摄时段",
    "wind": "核对倒影风况",
    "knowledge": "核对知识卡来源",
    "shooting": "整理拍摄方法与器材建议",
    "unsupported": "检查问题范围",
}


class Plan(BaseModel):
    model_config = ConfigDict(extra="forbid")
    # 模型只能选择有限个已注册动作，地点和气象数值由执行器从快照读取。
    actions: list[Tool] = Field(min_length=1, max_length=3)
    topic: str | None = Field(None, max_length=32)
    card: str | None = None
    explanation: str | None = Field(None, max_length=160)
    focus: Literal["low", "mid", "high", "general"] = "general"


# raw：模型返回的待校验计划文本。
# policy：服务端允许的主题和动作边界。
def parse_plan(raw: str, policy: Policy) -> Plan:
    """把配置中允许的摄影主题映射到同一个只读回答动作，不允许扩展工具权限。"""
    data = json.loads(raw)
    if isinstance(data, dict) and isinstance(data.get("actions"), list):
        actions = data["actions"]
        if len(actions) > 3:
            raise ValueError("最多选择三个动作")
        # 兼容把摄影主题填到动作列表里的输出。仅将已启用且不与工具同名的主题归一化。
        topics = [
            action
            for action in actions
            if isinstance(action, str) and action in policy.topics and action not in NAMES
        ]
        if topics:
            if data.get("topic") is not None and data["topic"] not in topics:
                raise ValueError("摄影主题与动作不一致")
            # 同时咨询器材和拍法时，两者共用一个回答动作。未知动作仍交给 Plan 拒绝。
            data["topic"] = data.get("topic") or topics[0]
            data["actions"] = [
                "shooting",
                *(a for a in actions if a not in topics and a != "shooting"),
            ]
        if data.get("focus") is None:
            data.pop("focus", None)
    return Plan.model_validate(data)


class State(TypedDict, total=False):
    question: str
    history: list[Turn]
    scene_issue: str
    event: Event
    client: httpx.AsyncClient
    # 图节点间传递剩余任务，每次执行后用缩短的列表覆盖旧值。
    todo: list[Tool]
    card: dict | None
    explanation: str | None
    mode: str
    focus: str
    answers: list[str]
    tokens: int
    nearby_names: list[str]
    steps: list[str]
