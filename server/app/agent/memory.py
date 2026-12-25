"""同地点三天预报中的场次切换与追问。对话只用于判断提问意图，预报数值从服务端快照读取。"""

import re
from datetime import date, datetime, timedelta

from pydantic import BaseModel, ConfigDict, Field

from app.domain.astronomy import TZ, Period
from app.domain.forecast import Event
from app.domain.photography import without_settings
from app.domain.places import LABELS, other_place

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


# e：包含地点、日期与早晚时段的场次对象。
def scene(e: Event) -> str:
    return (
        f"{LABELS[e.city]}{e.day.month}月{e.day.day}日{'朝霞' if e.period == 'morning' else '晚霞'}"
    )


MORNING = re.compile("朝霞|早霞|晨霞|日出|清晨|早上|早晨|[今明]早|[今明]晨|早起")
EVENING = re.compile("晚霞|夕阳|日落|黄昏|傍晚|晚上|[今明]晚|落日")
RELATIVE = ("今[日天早晚晨]", "明[日天早晚晨]", "后天|后日")
DATE = re.compile(r"(?<!\d)(?:(\d{4})[年./-])?(\d{1,2})[月./-](\d{1,2})[日号]?(?!\d)")


# selected：页面选中的默认场次，追问可以指向其他场次。
# events：当前快照内按日期和早晚排列的场次。
# question：当前用户提问，用于判断意图和相关性。
# history：通过场次与模式校验的近期问答摘要。
def select_scene(
    selected: Event, events: list[Event], question: str, history: list[Turn]
) -> tuple[Event, str]:
    """页面场次只作默认值。只能引用已验证快照里的场次，不能让模型构造取数参数。"""
    city = LABELS[selected.city]
    # 用日期和早晚定位快照内的场次，界面隐藏过期入口后也无需依赖其显示下标。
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
    # “今天”和“明天”以提问时的北京时间为准，用户当前选中的场次可能已经是明天。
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


# parts：工具生成的有序回答片段。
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
