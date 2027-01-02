"""只接受离线目录内的参考点。行政区代码是预报、地图与对话共用的地点标识。"""

import json
from collections import defaultdict

from app.core.config import ROOT

DIRECT = {"110000", "120000", "310000", "500000", "810000", "820000"}
_rows = json.loads((ROOT / "data/geography/places.json").read_text(encoding="utf-8"))
_names = {code: short for code, _, _, short, *_ in _rows}
CITIES: dict[str, tuple[float, float]] = {}
LABELS: dict[str, str] = {}
# 用目录中的上级代码区分市级参考点和下辖区县。
CITY_CENTERS: set[str] = set()
DISTRICT_PARENTS: dict[str, str] = {}
ALIASES: dict[str, str] = {}
AREA_NAMES: dict[str, set[str]] = defaultdict(set)
for code, parent, name, short, _, lat, lon in _rows:
    if not parent and code not in DIRECT:
        continue
    CITIES[code] = (lat, lon)
    district = parent and (parent in DIRECT or not parent.endswith("0000"))
    if district:
        DISTRICT_PARENTS[code] = parent
    elif code in DIRECT or name.endswith("市"):
        CITY_CENTERS.add(code)
    LABELS[code] = f"{_names[parent]}·{name}" if district else short
    ALIASES[code] = code
    for alias in (name, short):
        AREA_NAMES[alias].add(code)

for alias, matches in AREA_NAMES.items():
    if len(matches) == 1:
        ALIASES.setdefault(alias, next(iter(matches)))


# value：输入的地点名称或查询键。
def city_key(value: str) -> str:
    if value not in ALIASES:
        raise ValueError("请从地点列表中选择城市或区县")
    return ALIASES[value]


def catalog():
    """不可选的省级入口也参与导航。可选地点和预报计算共用同一参考点。"""
    for code, parent, name, short, syllables, lat, lon in _rows:
        yield dict(
            code=code,
            parent=parent,
            name=name,
            short=short,
            syllables=syllables,
            lat=lat,
            lon=lon,
            selectable=code in CITIES,
        )
