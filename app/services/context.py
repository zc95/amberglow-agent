"""同地点三天预报中的场次切换与追问。对话只用于判断提问意图，预报数值从服务端快照读取。"""

import re
from datetime import date, datetime, timedelta

from pydantic import BaseModel, ConfigDict, Field

from app.domain.forecast import LOW_CLOUD_GAP, TZ, Event, Level, Period
from app.domain.places import LABELS, other_place
from app.services.photography import without_settings

QUESTION_LIMIT = 100
ANSWER_LIMIT = 180


class Topic(BaseModel):
    model_config = ConfigDict(extra="forbid")
    day: date
    period: Period
    nearby_names: list[str] = Field(default_factory=list, max_length=4)


class Turn(BaseModel):
    model_config = ConfigDict(extra="forbid", str_strip_whitespace=True)
    # 已保存的旧对话可能超过新的提问上限，只有缩短的摘要会进入模型。
    question: str = Field(min_length=1, max_length=150)
    answer: str = Field(min_length=1, max_length=600)
    topic: Topic | None = None


def scene(e: Event) -> str:
    return (
        f"{LABELS[e.city]}{e.day.month}月{e.day.day}日{'朝霞' if e.period == 'morning' else '晚霞'}"
    )


MORNING = re.compile("朝霞|早霞|晨霞|日出|清晨|早上|早晨|[今明]早|[今明]晨|早起")
EVENING = re.compile("晚霞|夕阳|日落|黄昏|傍晚|晚上|[今明]晚|落日")
RELATIVE = ("今[日天早晚晨]", "明[日天早晚晨]", "后天|后日")
DATE = re.compile(r"(?<!\d)(?:(\d{4})[年./-])?(\d{1,2})[月./-](\d{1,2})[日号]?(?!\d)")


def select_scene(
    selected: Event, events: list[Event], question: str, history: list[Turn]
) -> tuple[Event, str]:
    """页面场次只作默认值。只能引用已验证快照里的场次，不能让模型构造取数参数。"""
    city = LABELS[selected.city]
    available = {(e.day, e.period): e for e in events if e.city == selected.city}
    if other_place(question, selected.city):
        return selected, f"当前预报覆盖{city}。要换地点，请点页面右上角的城市名，选好后再问。"
    base = selected
    if history and not re.search("当前|页面|选中|原来那场", question):
        topic = history[-1].topic
        if topic:
            base = available.get((topic.day, topic.period), selected)
        else:
            # 兼容旧客户端。只解析上轮提问，不能把回答中的数字当成预报。
            base, _ = select_scene(selected, events, history[-1].question, [])

    if re.search("什么是|怎么形成|如何形成|原理|区别|为什么.*(?:还有|会有|出现)", question):
        return base, ""
    today = datetime.now(TZ).date()
    days = {
        today + timedelta(days=i)
        for i, pattern in enumerate(RELATIVE)
        if re.search(pattern, question)
    }
    first, last = min(available)[0], max(available)[0]
    unavailable = f"这份{city}预报只覆盖{first.month}月{first.day}日至{last.month}月{last.day}日。可以问这几天的朝霞或晚霞。"
    if re.search("下周|大后天|昨天|昨日|昨晚|昨早|前天|下个月|上周", question):
        return selected, unavailable
    # 先排除 24-70mm、1/60 秒等参数，小数浓度、指数也不能按月日处理。
    question = without_settings(question)
    for match in DATE.finditer(question):
        year, month, day = match.groups()
        if "." in match[0] and not year and not match[0].endswith(("日", "号")):
            continue
        hits = {
            d
            for d, _ in available
            if (not year or d.year == int(year)) and d.month == int(month) and d.day == int(day)
        }
        if not hits:
            return selected, unavailable
        days.update(hits)
    rest = DATE.sub("", question)
    for n in re.findall(r"(?<![\d.])(\d{1,2})[日号]", rest):
        matching = {d for d, _ in available if d.day == int(n)}
        if not matching:
            return selected, unavailable
        days.update(matching)
    for weekday in re.findall(r"(?:星期|周)([一二三四五六日天])", question):
        matching = {
            d
            for d, _ in available
            if d.weekday() == "一二三四五六日".index(weekday.replace("天", "日"))
        }
        if not matching:
            return selected, unavailable
        days.update(matching)
    mornings, evenings = MORNING.search(question), EVENING.search(question)
    if len(days) > 1 or (mornings and evenings):
        return selected, "你想先看哪一场？可以说「明早」或「明晚」，我会分别看云量和拍摄时段。"
    period = "morning" if mornings else "evening" if evenings else base.period
    target = available.get((next(iter(days), base.day), period))
    return (target, "") if target else (selected, unavailable)


def quality_question(question: str, e: Event) -> bool:
    """只有明确查询本地预报的短句直接读数，其他表述留给规划器。"""
    text = re.sub(r"[\s，,？?！!。]", "", question)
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


def short_answers(parts: list[str]) -> list[str]:
    """按完整句分配展示预算，避免把数字或单位截断。"""
    result = []
    remaining = ANSWER_LIMIT
    for part in parts:
        if remaining <= 0:
            break
        if len(part) > remaining:
            end = max(part.rfind(c, 0, remaining) for c in "。！？")
            part = part[: end + 1] if end >= 0 else ""
        if part:
            result.append(part)
            remaining -= len(part) + 1
    return result or ["请缩小问题范围，例如问「明晚几点拍？」。"]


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
