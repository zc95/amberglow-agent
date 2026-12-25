"""限制摄影建议中可附带的预报信息，避免把模型生成的数字当成气象读数。"""

import re
import unicodedata

from app.domain.photography import FILTER, SUPPORT, without_settings


# question：当前用户提问，用于判断意图和相关性。
# actions：规划器提出的待选工具列表。
def supporting_tools(question: str, actions: list[str]) -> list[str]:
    """只在用户同时追问气象指标时附上服务端读数。"""
    checks = {
        "time": "几点|时段|方位",
        "wind": "风速|风多大|风大吗",
        "surface": "能见度|雾|下雨|降水|PM2",
        "forecast": "云量|晚霞质量|朝霞质量|值得去",
    }
    return [t for t in actions if t in checks and re.search(checks[t], question, re.I)][:2]


# text：模型生成的拍摄建议，逐句检查后才允许展示。
# question：当前用户提问，用于判断意图和相关性。
def validated_advice(text: str, question: str) -> str:
    """按完整句校验拍摄建议。过滤后仍须回应用户问到的器材。"""
    if re.search(r"https?://|www\.|[<>]", unicodedata.normalize("NFKC", text), re.I):
        return ""
    sentences = re.split(r"(?<=[。！？])", text)
    text = "".join(
        sentence
        for sentence in sentences
        if not re.search(
            r"预报显示|云量预报|降水量|雨量|GFS|ECMWF|%|一定会|保证|必然会|\d",
            without_settings(sentence),
            re.I,
        )
    ).strip()
    if FILTER.search(question) and not re.search("减光|滤镜|ND|镜片", text, re.I):
        return ""
    if SUPPORT.search(question) and not re.search(
        "脚架|架子|架稳|手持|防抖|支撑|固定相机|稳住", text
    ):
        return ""
    return text
