"""核对回答中的带标签读数，不根据用户的措辞路由或代查天气。"""

import re
import unicodedata
from collections.abc import Callable, Iterable
from decimal import Decimal

from app.domain.forecast import MODELS

# 每种单位只与对应的工具字段比较。比较差值、阈值和拍摄参数不属于直接读数。
CLOUDS = {"低": "low", "中": "mid", "高": "high"}
METRIC = r"[低中高]层?云(?:层)?(?:量|覆盖率)?|风速|能见度|降水概率|降雨概率|PM2\.5|火烧云指数|AOD|日出(?:时间)?|日落(?:时间)?"
LABEL = re.compile(METRIC, re.I)
READING = re.compile(
    rf"(?P<label>{METRIC})(?:[:=]|预计|预报|大约|约|为|是|在|有|只有|仅|达到|左右|\s)*"
    r"(?P<number>\d{1,2}:\d\d|\d+(?:\.\d+)?)(?![\d.:])\s*"
    r"(?P<unit>%|公里|千米|km|米/秒|米每秒|m/s|米|m|分)?",
    re.I,
)
BOUNDARY = re.compile(r"[。！？；\n]")


def plain(text: str) -> str:
    return unicodedata.normalize("NFKC", text).replace("*", "").replace("`", "")


def readings(text: str):
    """仅提取明确关联到指标的值。保留原文精度，区分时间和持续时长。"""
    for match in READING.finditer(plain(text)):
        label, number, unit = match.groups()
        unit = (unit or "").lower()
        if label.startswith(("日出", "日落")):
            if ":" in number:
                yield ("sunrise" if label.startswith("日出") else "sunset"), number.zfill(5), 1
        elif ":" in number:
            continue
        elif label[0] in CLOUDS and unit == "%":
            yield CLOUDS[label[0]], number, 1
        elif label in ("降水概率", "降雨概率") and unit == "%":
            yield "precipitation_probability_pct", number, 1
        elif label.upper() == "PM2.5":
            yield "pm2_5_ug_m3", number, 1
        elif label == "风速" and unit in ("米/秒", "米每秒", "m/s"):
            yield "wind_mps", number, 1
        elif label == "能见度" and unit in ("km", "千米", "公里", "m", "米"):
            yield "visibility_m", number, 1000 if unit in ("km", "千米", "公里") else 1
        elif label == "火烧云指数" and unit in ("", "分"):
            # 指数的量表范围说明不代表现场读数。
            if number == "0" and re.match(r"[-–—~〜至到]\s*100(?!\d)", match.string[match.end() :]):
                continue
            yield "glow_index", number, 1
        elif label.upper() == "AOD" and not unit:
            yield "aod", number, 1


def verified(text: str, records: Iterable[dict]) -> bool:
    # 只在同一分句里绑定明确的模式与地点，不把上句的模式猜作下句的条件。
    records = list(records)
    for clause in re.split(r"[,、;。!?\n]", plain(text)):
        claims = list(readings(clause))
        if not claims:
            continue
        models = {name for name in MODELS if name in clause.upper()}
        cities = {row["city"] for row in records if row.get("city") and row["city"] in clause}
        selected = [
            row
            for row in records
            if (not models or row.get("forecast_model") in models)
            and (not cities or row.get("city") in cities)
        ]
        for field, number, factor in claims:
            candidates = []
            for row in selected:
                source = row.get("cloud_cover_pct", {}) if field in CLOUDS.values() else row
                if source.get(field) is not None:
                    candidates.append(source[field])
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
                    {**row, "forecast_model": data["forecast_model"]} for row in data["readings"]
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
