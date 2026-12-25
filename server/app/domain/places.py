"""只接受离线目录内的参考点。三个旧地点保留原键，兼容已保存的对话。"""

import json
from collections import defaultdict

from app.core.config import ROOT

LEGACY = {"320500": "苏州", "310000": "上海", "330100": "杭州"}
DIRECT = {"110000", "120000", "310000", "500000", "810000", "820000"}
_rows = json.loads((ROOT / "data/places.json").read_text())
_names = {code: short for code, _, _, short, *_ in _rows}
CITIES: dict[str, tuple[float, float]] = {}
LABELS: dict[str, str] = {}
ALIASES: dict[str, str] = {}
AREA_NAMES: dict[str, set[str]] = defaultdict(set)
# 市级简称中容易与摄影词汇混淆的词，只匹配完整地名。
CITY_NAMES = {
    short
    for code, parent, name, short, *_ in _rows
    if code in DIRECT or (parent.endswith("0000") and name.endswith("市"))
} - {"朝阳", "日照", "东方", "白山", "黄山", "东山", "海东", "西安区"}
for code, parent, name, short, _, lat, lon in _rows:
    if not parent and code not in DIRECT:
        continue
    key = LEGACY.get(code, code)
    CITIES[key] = (lat, lon)
    district = parent and (parent in DIRECT or not parent.endswith("0000"))
    LABELS[key] = f"{_names[parent]}·{name}" if district else short
    ALIASES[code] = key
    for alias in (name, short):
        AREA_NAMES[alias].add(key)

MUNICIPALITIES = tuple(
    ALIASES[code]
    for code, parent, name, *_ in _rows
    if code in DIRECT or (parent.endswith("0000") and name.endswith("市"))
)

for alias, matches in AREA_NAMES.items():
    if len(matches) == 1:
        ALIASES.setdefault(alias, next(iter(matches)))
ALIASES.update({k: k for k in LEGACY.values()})
# 兼容原三城的参考点，避免同一份历史快照改变位置。
CITIES.update({"苏州": (31.30, 120.60), "上海": (31.23, 121.47), "杭州": (30.27, 120.15)})


# value：输入的地点名称或查询键。
def city_key(value: str) -> str:
    if value not in ALIASES:
        raise ValueError("请从地点列表中选择城市或区县")
    return ALIASES[value]


# 判断提问是否指向快照之外的地点，避免把当前预报套用到其他城市。
# question：当前用户提问，用于判断意图和相关性。
# key：当前地点的业务查询键。
def other_place(question: str, key: str) -> bool:
    """仅识别明确的地名，避免把“朝阳”“日照”“东西”等普通词判为换城。"""
    question = question.replace("北京时间", "")
    current = LABELS[key]
    for name, keys in AREA_NAMES.items():
        if name in question and name not in current and key not in keys:
            if name in CITY_NAMES or (
                len(name) >= 3 and name.endswith(("区", "市", "县", "旗", "州"))
            ):
                if not any(current.startswith(LABELS[k] + "·") for k in keys):
                    return True
    return False


def catalog():
    """不可选的省级入口也参与导航。可选地点和预报计算共用同一参考点。"""
    for code, parent, name, short, syllables, lat, lon in _rows:
        key = LEGACY.get(code, code)
        lat, lon = CITIES.get(key, (lat, lon))
        yield dict(
            code=code,
            key=key,
            parent=parent,
            name=name,
            short=short,
            syllables=syllables,
            lat=lat,
            lon=lon,
            selectable=key in CITIES,
        )
