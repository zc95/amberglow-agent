"""限定发送给模型的预报字段、对话摘要与检索内容。"""

import json

from app.agent.memory import Turn, scene
from app.agent.policy import Instructions
from app.domain.forecast import Event


# instructions：本轮固定使用的策略和提示词配置。
# event：本次计算或回答所依据的预报场次。
# q：当前问题文本。
# history：通过场次与模式校验的近期问答摘要。
# hits：检索并重排后允许引用的候选知识卡。
# ended：拍摄窗口是否已结束，用于区分回看和出发建议。
# issue：场次无法匹配时的原因，正常时为空。
# practical：是否在询问摄影实操。
# settings_request：是否需要具体的拍摄参数建议。
# need_report：是否需要把本场预报字段放入模型上下文。
def build_messages(
    instructions: Instructions,
    event: Event,
    q: str,
    history: list[Turn],
    hits: list[dict],
    *,
    ended: bool,
    issue: str | None,
    practical: bool,
    settings_request: bool,
    need_report: bool,
) -> list[tuple[str, str]]:
    # 显式挑选模型可见的卡片字段。引用链接留在服务端，最后按卡片编号取回。
    catalog = json.dumps(
        [{key: c[key] for key in ("id", "title", "answer", "limit")} for c in hits],
        ensure_ascii=False,
        separators=(",", ":"),
    )
    system = instructions.prompt(ended=ended, outside=bool(issue), practical=practical)
    # 按轮数和每条文本长度同时截断，控制连续追问时的上下文开销。
    turns = [{"question": t.question[:64], "answer": t.answer[:72]} for t in history[-3:]]
    payload = {}
    if settings_request:
        payload["拍摄场景"] = "未指定" if issue else "朝霞" if event.period == "morning" else "晚霞"
        system += (
            "本轮询问拍摄参数，选 technique，card 填 null。沿用前文明确的拍摄对象，"
            "前文仅讨论气象时按拍摄场景给风光起步参数。用光圈优先、ISO、快门和高光检查说明如何调整。"
            "不把气象指标当成相机设置，不假设用户设备。"
        )
    if need_report:
        payload["场次"] = "无对应预报" if issue else scene(event)
        if not issue and not ended:
            payload["拍摄建议"] = event.shooting.label
        payload["本场报告"] = (
            {}
            if issue
            else event.model_dump(
                mode="json",
                include={
                    "forecast_model",
                    "level",
                    "models",
                    "aod",
                    "surface",
                    "vividness",
                    "vividness_index",
                    "direction",
                },
            )
        )
    if practical and turns:
        payload["更早的提问"] = [t["question"] for t in turns[:-1]]
        payload["上轮提问"] = turns[-1]["question"]
        payload["上轮回答摘要"] = turns[-1]["answer"]
    else:
        payload["最近问答"] = turns
    payload["新问题"] = q
    context = json.dumps(payload, ensure_ascii=False, separators=(",", ":"))
    return [("system", system + "检索资料" + catalog), ("human", context)]
