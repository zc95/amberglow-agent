"""只接受离线目录内的参考点。三个旧地点保留原键，兼容已保存的对话。"""

import json
from collections import defaultdict

from app.core.config import ROOT

LEGACY = {"320500": "苏州", "310000": "上海", "330100": "杭州"}
DIRECT = {"110000", "120000", "310000", "500000", "810000", "820000"}
_rows = json.loads((ROOT / "data/geography/places.json").read_text(encoding="utf-8"))
_names = {code: short for code, _, _, short, *_ in _rows}
CITIES: dict[str, tuple[float, float]] = {}
LABELS: dict[str, str] = {}
# 用目录中的上级代码区分市级参考点和下辖区县，兼容旧版城市键。
CITY_CENTERS: set[str] = set()
DISTRICT_PARENTS: dict[str, str] = {}
ALIASES: dict[str, str] = {}
AREA_NAMES: dict[str, set[str]] = defaultdict(set)
for code, parent, name, short, _, lat, lon in _rows:
    if not parent and code not in DIRECT:
        continue
    key = LEGACY.get(code, code)
    CITIES[key] = (lat, lon)
    district = parent and (parent in DIRECT or not parent.endswith("0000"))
    if district:
        DISTRICT_PARENTS[key] = LEGACY.get(parent, parent)
    elif code in DIRECT or name.endswith("市"):
        CITY_CENTERS.add(key)
    LABELS[key] = f"{_names[parent]}·{name}" if district else short
    ALIASES[code] = key
    for alias in (name, short):
        AREA_NAMES[alias].add(key)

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
