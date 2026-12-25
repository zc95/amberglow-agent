"""不依赖模型的时段直查和规划回退规则。"""

import re

from app.agent.contracts import PARTICLES, Plan


# q：当前问题文本。
# has_history：是否存在可用于理解追问的历史记录。
def is_time_request(q: str, *, has_history: bool) -> bool:
    """区分具体时段、接续追问和需要解释的摄影问题。"""
    light_query = re.search(
        "金色时刻|黄金时刻|黄金时间|蓝调|月升|月落|月亮方位|民用晨光|民用暮光", q
    )
    if (
        light_query
        and (
            re.search("几点|时间|时段|何时|什么时候|多久|方位", q)
            or re.fullmatch(
                r"(?:今早|今晚|明早|明晚)?(?:蓝调时刻|金色时刻|黄金时刻|月升|月落)[？?]?", q
            )
        )
        and not re.search("什么是|为什么|怎么拍|参数|曝光", q)
    ):
        return True
    if has_history and re.fullmatch(
        r"(那|所以)?(大概|要)?几点(钟|去|到|拍|开拍|开始|日出|日落|去拍)?[呢啊呀吗？?！!。]*", q
    ):
        return True
    return False


# 按优先级返回首个匹配方案。更具体的复合问题要排在通用关键词之前。
# q：当前问题文本。
def rules(q: str) -> Plan:
    if PARTICLES.search(q):
        if re.search("光路|挡光|遮挡", q):
            return Plan(actions=["surface", "direction"])
        return Plan(actions=["surface"])
    if re.search("aod|气溶胶|霞光指数|鲜艳度|蓝调|水晶天|卫星云图|什么是|原理|怎么形成", q, re.I):
        return Plan(actions=["knowledge"])
    if re.search("能见度|雨势|[大中小阵下有]雨|降水|降雨|雾|霾|带伞", q):
        return Plan(actions=["surface"])
    if re.search("倒影|湖面|风速", q):
        return Plan(actions=["wind"])
    if re.search("几点|时段|时间|方位|朝哪", q):
        return Plan(actions=["time"])
    if re.search("光路|西边|东边|方向|遮挡|复查", q):
        return Plan(actions=["forecast", "direction"])
    if re.search("为什么会|低云为什么", q):
        return Plan(actions=["knowledge"])
    if re.search("拍摄条件|预报分歧|云量|会烧|能烧|有霞|能看到霞", q):
        return Plan(actions=["forecast", "knowledge"])
    return Plan(actions=["unsupported"])
