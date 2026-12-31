"""核对回答中的带标签读数，不根据用户的措辞路由或代查天气。"""

import re
import unicodedata
from collections.abc import Callable, Iterable
from datetime import datetime, timedelta
from decimal import Decimal

from app.domain.astronomy import TZ
from app.domain.forecast import MODELS

# 每种单位只与对应的工具字段比较。比较差值、阈值和拍摄参数不属于直接读数。
CLOUDS = {"低": "low", "中": "mid", "高": "high"}
METRIC = r"[低中高]层?云(?:层)?(?:量|覆盖率)?|风速|能见度|降水概率|降雨概率|PM2\.5|火烧云指数|AOD|日出(?:时间)?|日落(?:时间)?"
LABEL = re.compile(METRIC, re.I)
READING = re.compile(
    rf"(?P<label>{METRIC})(?:[:=,、]|将|预计|预报|大约|大概|大致|约|占比?|为|是|在|有|只有|仅|达到|左右|\s)*"
    r"(?P<number>\d{1,2}:\d\d|\d+(?:\.\d+)?)(?![\d:]|\.\d)\s*"
    r"(?P<unit>%|公里|千米|km|米/秒|米每秒|m/s|米|m|分)?",
    re.I,
)
BOUNDARY = re.compile(r"[。！？；\n]")


def plain(text: str) -> str:
    return unicodedata.normalize("NFKC", text).replace("*", "").replace("`", "")


def readings(text: str):
    """仅提取明确关联到指标的值。保留原文精度，区分时间和持续时长。"""
    for match in READING.finditer(plain(text)):
        yield from matched_readings(match)


def matched_readings(match: re.Match[str]):
    label, number, unit = match.groups()
    unit = (unit or "").lower()
    if label.startswith(("日出", "日落")):
        if ":" in number and unit:
            yield None, number, 1
        elif ":" in number:
            yield ("sunrise" if label.startswith("日出") else "sunset"), number.zfill(5), 1
    elif ":" in number:
        return
    elif label[0] in CLOUDS and unit == "%":
        yield CLOUDS[label[0]], number, 1
    elif label in ("降水概率", "降雨概率") and unit == "%":
        yield "precipitation_probability_pct", number, 1
    elif label.upper() == "PM2.5" and not unit:
        yield "pm2_5_ug_m3", number, 1
    elif label == "风速" and unit in ("米/秒", "米每秒", "m/s"):
        yield "wind_mps", number, 1
    elif label == "能见度" and unit in ("km", "千米", "公里", "m", "米"):
        yield "visibility_m", number, 1000 if unit in ("km", "千米", "公里") else 1
    elif label == "火烧云指数" and unit in ("", "分"):
        # 指数的量表范围说明不代表现场读数。
        if number == "0" and re.match(r"[-–—~〜至到]\s*100(?!\d)", match.string[match.end() :]):
            return
        yield "glow_index", number, 1
    elif label.upper() == "AOD" and not unit:
        yield "aod", number, 1
    elif unit:
        # 明确写了不匹配的单位（如指数 56%），不能当成没有读数。
        yield None, number, 1


# 避免把摄影参数（快门 1/2 秒、曝光 10-20 秒）误识别为日期。
CALENDAR = re.compile(
    r"(?<![\d/])(?:(\d{4})[-/年])?(\d{1,2})(?:月|/|(?<=\d\d)-)(\d{1,2})日?"
    r"(?!\d|\s*(?:秒|分钟|小时|档|米|公里|%|mm|s\b))",
    re.I,
)
PERIOD = {
    "morning": re.compile("朝霞|日出|早上|清晨|早晨|早间|今早|明早|晨间|上午"),
    "evening": re.compile("晚霞|日落|晚上|傍晚|今晚|明晚|黄昏|夕阳"),
}
RELATIVE = ("今天|今日|今早|今晚", "明天|明日|明早|明晚")


def qualifiers(clause: str, records: list[dict], today):
    days = {
        str(today + timedelta(days=i))
        for i, pattern in enumerate(RELATIVE)
        if re.search(pattern, clause)
    }
    for year, month, day in CALENDAR.findall(clause):
        for d in (today, today + timedelta(days=1)):
            if (not year or int(year) == d.year) and (int(month), int(day)) == (d.month, d.day):
                days.add(str(d))
                break
        else:
            days.add(f"{year or today.year}-{int(month):02d}-{int(day):02d}")
    cities = {r["city"] for r in records if r.get("city") and r["city"] in clause}
    # 同时查到市和下辖区时，优先完整地名。
    cities = {c for c in cities if not any(c != other and c in other for other in cities)}
    return {
        "forecast_model": {name for name in MODELS if name in clause.upper()},
        "city": cities,
        "day": days,
        "period": {k for k, pattern in PERIOD.items() if pattern.search(clause)},
    }


def reading_clauses(sentence: str):
    """同一分句可能连续介绍两场，前一个读数不能借用后面才出现的限定。"""
    # 先匹配读数，避免将「低云占比，约为 20%」中的逗号当成分句边界。
    start = 0
    for match in READING.finditer(sentence):
        for part in re.split("[,、]", sentence[start : match.start()]):
            if part:
                yield part, ()
        yield match.group(), matched_readings(match)
        start = match.end()


def verified(text: str, records: Iterable[dict]) -> bool:
    records = list(records)
    today = datetime.now(TZ).date()
    available = {k for row in records for k, v in row.items() if v is not None}
    for sentence in re.split(r"[;。!?\n]|\.(?!\d)", plain(text)):
        scope = {}
        for clause, claims in reading_clauses(sentence):
            # 同一句可省略共同限定，如「苏州明早，GFS 低云…，ECMWF 低云…」。
            for key, values in qualifiers(clause, records, today).items():
                if values and key in available:
                    scope[key] = values
            for field, number, factor in claims:
                if field is None:
                    return False
                selected = [
                    row
                    for row in records
                    if all(str(row.get(k)) in values for k, values in scope.items())
                ]
                sources = [
                    row.get("cloud_cover_pct", {}) if field in CLOUDS.values() else row
                    for row in selected
                ]
                candidates = [source[field] for source in sources if source.get(field) is not None]
                if not matches(field, number, factor, candidates):
                    return False
    return True


def matches(field: str, number: str, factor: int, candidates: list) -> bool:
    if field in ("sunrise", "sunset"):
        return any(stamp[11:16] == number for stamp in candidates)
    # 只允许与显示精度相符的舍入，例如 15320 米显示为 15.3 公里。
    value = Decimal(number)
    margin = (
        Decimal(0) if field == "glow_index" else Decimal(1).scaleb(value.as_tuple().exponent) / 2
    )
    return any(abs(Decimal(str(v)) / factor - value) <= margin for v in candidates)


class ReadingStream:
    """普通文字即时推送。指标后的数字等到句末再核对，避免半个数字先显示。"""

    def __init__(self, emit: Callable[[str], None], results: dict):
        self.emit = emit
        self.records = []
        for (name, _), data in results.items():
            if "error" in data:
                continue
            if name == "get_forecast":
                self.records.append(data)
            if name == "get_nearby_glow":
                self.records.extend(
                    {
                        **row,
                        "forecast_model": data["forecast_model"],
                        "day": data.get("day"),
                        "period": data.get("period"),
                    }
                    for row in data["readings"]
                )
        self.line = ""
        self.sent = 0
        self.invalid = False

    def push(self, part: str):
        if self.invalid:
            return
        start = 0
        for end in BOUNDARY.finditer(part):
            self.line += part[start : end.end()]
            self.finish()
            start = end.end()
        # 已有待核对的数字时，后续内容直接等到句末。
        buffering = self.sent < len(self.line)
        self.line += part[start:]
        if self.invalid or not self.line or buffering:
            return
        clean = plain(self.line)
        label = LABEL.search(clean)
        if not label or not re.search(r"\d", clean[label.end() :]):
            self.flush()

    def flush(self):
        if self.sent < len(self.line):
            self.emit(self.line[self.sent :])
            self.sent = len(self.line)

    def finish(self):
        if self.invalid or not verified(self.line, self.records):
            self.invalid = True
        else:
            self.flush()
        self.sent = 0
        self.line = ""
