"""用当前场次的分层云量解释拍摄条件，区分模式分歧与数据缺失。"""

import re

from app.agent.memory import DATE, scene
from app.domain.forecast import LOW_CLOUD_GAP, Event, Level
from app.domain.places import LABELS


# question：当前用户提问，用于判断意图和相关性。
# e：包含地点、日期与早晚时段的场次对象。
def quality_question(question: str, e: Event) -> bool:
    """只有明确查询本地预报的短句直接读数，其他表述留给规划器。"""
    text = re.sub(r"[\s，,？?！!。]", "", question)
    # 先去掉当前地名和时间修饰，再识别用户是否单纯询问本场质量。
    for name in LABELS[e.city].split("·"):
        text = re.sub(re.escape(name) + "市?", "", text)
    text = DATE.sub("", text)
    text = re.sub(
        r"(?:今天|明天|后天|今日|明日|后日|今晚|今早|明晚|明早|早上|晚上|傍晚|清晨|[0-9]{1,2}[号日])",
        "",
        text,
    )
    return bool(
        re.fullmatch(
            r"(?:那|请问|帮我看看|看下|看看)?的?(?:有|会有|能看到)?"
            r"(?:晚霞|朝霞|火烧云|日落|日出)?的?(?:质量|效果|条件|情况|预报)?"
            r"(?:怎样|咋样|怎么样|如何|好看|好不好|能拍|有|有戏|烧不烧|会烧|能烧|能看到)?[呀啊嘛吗呢]*",
            text,
        )
        and (
            re.search(
                "霞|火烧云|日落|日出|今早|今晚|明晚|明早|质量|烧不烧|会烧|能烧|怎么[样]|咋样|如何|[今明后]天",
                question,
            )
        )
    )


# e：包含地点、日期与早晚时段的场次对象。
def outlook(e: Event) -> str:
    """质量问题先说实际评级、主要依据，再给拍摄时间。"""
    if e.level == Level.UNKNOWN:
        return explain(e, "质量如何")
    advice = e.shooting
    index = e.vividness_index
    color = (
        f"{e.forecast_model or 'ECMWF'} 火烧云鲜艳度 {index:.3f}（{e.vividness}）。"
        if index is not None
        else ""
    )
    if e.ended:
        return (
            f"{scene(e)}参考时段已结束。{e.reason.partition('。')[0]}。"
            f"{advice.conditions}{color}仅凭预报无法确认现场效果。"
        )
    return (
        f"{scene(e)}，拍摄建议为「{advice.label}」。{advice.summary}"
        f"{color}参考时段 {e.start:%H:%M}–{e.end:%H:%M}，太阳在{e.direction}方向。"
    )


# q：当前问题文本。
def report_question(q: str) -> bool:
    return bool(
        re.search(
            "无法判断|不能判断|判断不了|待确认|看不准|为什么这么|为啥这么|怎么判断的|"
            "为何这样|这个判断|这个结果|条件较|预报分歧|两套.*差|怎么差这么|"
            "谨慎出发|拍摄建议|适合出发|要不要出发|值得(?:出发|专程|出门|去|早起|拍)|^值得吗|要不要早起|有必要早起|有戏|没戏|还去吗|去不去|"
            "^(那|所以|这)?(为啥|为什么|啥意思|什么意思|怎么说|怎么办|能拍吗)[呢啊呀吗？?！!。]*$",
            q,
        )
    )


# e：包含地点、日期与早晚时段的场次对象。
# question：当前用户提问，用于判断意图和相关性。
# follow_up：是否按追问方式补充说明。
def explain(e: Event, question: str, *, follow_up: bool = False) -> str:
    """与分级使用同一阈值，分别说明暂无数据、模式冲突和有明确等级的情况。"""
    name = scene(e)
    slot = f"{e.valid_at:%H:%M}"
    a, b = e.models["GFS"], e.models["ECMWF"]
    ended = e.ended
    if ended:
        name += "的参考拍摄时段已结束"
    if "光板" in question:
        if "什么" in question or "意思" in question:
            return "摄影里说的光板天，通常指天空几乎无云，画面缺少云层纹理。"
        if any(None in (m.low, m.mid, m.high) for m in (a, b)):
            return f"{name}，分层云量暂无数据，无法判断天空是否接近无云。"
        clear = [max(m.low, m.mid, m.high) < 10 for m in (a, b)]
        summary = (
            "两套预报各层云量都不到 10%，可能接近光板天。"
            if all(clear)
            else (
                "两套预报对是否接近无云有分歧。"
                if any(clear)
                else "两套预报都显示有云，不太像光板天。"
            )
        )
        return f"{name}，{summary}{slot} 低、中、高云量分别为 GFS {a.low:g}%、{a.mid:g}%、{a.high:g}%，ECMWF {b.low:g}%、{b.mid:g}%、{b.high:g}%。机位视野还要看现场。"
    for field, layer in (("high", "高云"), ("mid", "中云"), ("low", "低云")):
        if (
            layer in question
            and not report_question(question)
            and getattr(a, field) is not None
            and getattr(b, field) is not None
        ):
            left, right = getattr(a, field), getattr(b, field)
            diff = abs(left - right)
            summary = f"{name}，{slot} 的{layer}量为 GFS {left:g}%、ECMWF {right:g}%，相差 {diff:g} 个百分点。"
            if layer != "低云" and e.level == Level.UNKNOWN:
                return summary + "这层云可能被阳光照亮，但仅凭它还无法确定能否看到霞光。"
            return summary + ("仅凭预报无法确认现场实况。" if ended else e.shooting.summary)
    if e.level == Level.UNKNOWN:
        missing = [
            f"{model} 的{label}"
            for model, m in e.models.items()
            for key, label in (("low", "低云量"), ("mid", "中云量"), ("high", "高云量"))
            if getattr(m, key) is None
        ]
        if missing:
            hint = "暂无数据不代表没有云。" if ended else "暂无数据不代表没有云，建议稍后刷新。"
            return f"{name}，{slot} 缺少{'、'.join(missing)}，暂时无法判断。{e.shooting.conditions}{hint}"
        gap = abs(a.low - b.low)
        if gap > LOW_CLOUD_GAP:
            reason = (
                f"{name}，{slot} 的低云量预报是 GFS {a.low:g}%、ECMWF {b.low:g}%，"
                f"相差 {gap:g} 个百分点，超过本站 {LOW_CLOUD_GAP} 个百分点的经验阈值。"
                f"低云遮挡程度还不确定，仍有可能看到霞光。{e.shooting.conditions}"
            )
            if ended:
                return (
                    f"{name}。{slot} 的低云量预报为 GFS {a.low:g}%、ECMWF {b.low:g}%，"
                    f"相差 {gap:g} 个百分点，超过本站 {LOW_CLOUD_GAP} 个百分点的分歧阈值。"
                    f"{e.shooting.conditions}仅凭预报无法确认现场是否出现霞光，也不能判定哪套更准。"
                )
            if re.search("哪个准|信谁|相信谁|更准|听谁|哪个靠谱", question):
                return f"仅凭{scene(e)}这次预报，不能认定哪套更准。两者对低云量的判断相差 {gap:g} 个百分点，出发前建议看更新后分歧是否缩小。"
            if re.search("值得|早起|去吗|专程|去不去|有戏|没戏|怎么办", question):
                advice = f"如果是专程去拍，建议先别急着出发。参考拍摄时段从 {e.start:%H:%M} 开始，出门前先复查{e.direction}方向的云层。"
                if follow_up:
                    return (
                        f"两套预报对低云量的判断仍相差 {gap:g} 个百分点。{e.shooting.conditions}"
                        + advice
                    )
                return reason + advice
            return (
                reason
                + f"出发前可再看看{e.direction}（{'日出' if e.period == 'morning' else '日落'}方向）有没有云隙。"
            )
    if a.low is None or b.low is None:
        return f"{name}，{e.forecast_model} 预报显示{e.reason}另一套低云资料缺测。"
    summary = f"{name}，{slot} 的低云量预报是 GFS {a.low:g}%、ECMWF {b.low:g}%。"
    if ended:
        return (
            summary
            + f"云层条件为「{e.level}」。{e.reason.partition('。')[0]}。"
            + e.shooting.conditions
            + "仅凭预报无法确认现场是否出现霞光。"
        )
    advice = e.shooting
    return f"{name}，拍摄建议为「{advice.label}」。{advice.summary}{slot} 低云量预报为 GFS {a.low:g}%、ECMWF {b.low:g}%。"
