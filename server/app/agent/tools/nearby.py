"""周边城市只读工具。和地图共享格点、模式与插值口径。"""

import asyncio
import math
import re

import httpx

from app.agent.memory import Turn
from app.domain.forecast import Event, Frame, vividness_label
from app.domain.places import CITIES, LABELS, MUNICIPALITIES
from app.infrastructure import atlas

AREA = re.compile(
    "周边|隔壁|附近|周围|邻近|相邻|周遭|邻市|邻城|其他城市|其它城市|别的城市|哪些城市|哪几个城市"
)
MORE = re.compile(
    r"^(?:那|还有)?(?:其他|其它|别的|另外|更多|其余)(?:几个)?(?:城市|地方|市)?(?:有吗|呢|怎么样)?[呀啊？?！!。]*$|^还有(?:呢|吗|哪些城市)[？?]*$"
)
GLOW = re.compile("朝霞|晚霞|火烧云|霞光|有霞|看霞|拍霞|会烧|能烧|大烧|鲜艳度|日出|日落")


# question：当前用户提问，用于判断意图和相关性。
# history：通过场次与模式校验的近期问答摘要。
def regional_request(question: str, history: list[Turn]) -> bool:
    """明确的跨城问题保护规则，避免单城快速路径覆盖区域意图。"""
    if MORE.fullmatch(question):
        return "城市" in question or bool(
            history and history[-1].topic and history[-1].topic.nearby_names
        )
    return bool(
        AREA.search(question)
        and GLOW.search(question)
        and not re.search("怎么拍|参数|光圈|机位|镜头|原理|形成|几点|时间", question)
    )


# frame：对应场次的区域网格及中心坐标。
# event：本次计算或回答所依据的预报场次。
# point：目标城市的纬度和经度，单位为度。
def interpolate(frame: Frame, event: Event, point: tuple[float, float]) -> float | None:
    # 与 apps/web/src/utils/map/regionGrid.ts 一致。缺测权重过半时不外推。
    values = frame.glow.get(event.forecast_model or "ECMWF", [])
    n = frame.size - 1
    if n < 1 or len(values) != frame.size**2:
        return None

    # 经度向东递增，网格行号向南递增，因此纬度差需要反向换算。
    # p：待换算成网格列行号的纬度和经度。
    def position(p):
        return ((p[1] - frame.center[1]) / 3.5 + 0.5) * n, (0.5 - (p[0] - frame.center[0]) / 3) * n

    x, y = position(point)
    if not (0 <= x <= n and 0 <= y <= n):
        return None
    col, row = min(int(x), n - 1), min(int(y), n - 1)
    total = weight = 0.0
    for j in (row, row + 1):
        for i in (col, col + 1):
            v = values[j * frame.size + i]
            if v is not None and math.isfinite(v):
                w = (1 - abs(x - i)) * (1 - abs(y - j))
                total += w * v
                weight += w
    if weight <= 0.5:
        return None
    # 按有效格点的权重重新归一化，避免缺测格点被当成零分。
    base = total / weight
    local = event.vividness_index
    if not frame.location or local is None:
        return base
    ax, ay = position(frame.location)
    d2 = (x - ax) ** 2 + (y - ay) ** 2
    if d2 == 0:
        return local
    if d2 >= 1:
        return base
    aligned = abs(ax - round(ax)) < 1e-9 and abs(ay - round(ay)) < 1e-9
    w = (1 if aligned else (x - round(x)) ** 2 + (y - round(y)) ** 2) * (1 - d2) ** 2
    return base + (local - base) * w / (w + d2)


# client：应用生命周期内复用的异步 HTTP 客户端。
# event：本次计算或回答所依据的预报场次。
# question：当前用户提问，用于判断意图和相关性。
# history：通过场次与模式校验的近期问答摘要。
async def nearby(
    client: httpx.AsyncClient, event: Event, question: str, history: list[Turn]
) -> tuple[str, list[str]]:
    city = LABELS[event.city].split("·")[0]
    period = "朝霞" if event.period == "morning" else "晚霞"
    prefix = f"{city}周边 {event.day:%m月%d日}{period}（{event.forecast_model or 'ECMWF'}）"
    if event.ended:
        return prefix + "的拍摄时段已结束，不能用预报确认各地是否出现霞光。", []
    try:
        frames = await asyncio.wait_for(atlas.regional(client, event.city, [event], "cloud"), 8)
    except (TimeoutError, httpx.HTTPError, ValueError):
        frames = []
    if not frames:
        return prefix + "暂缺区域云量，无法判断周边情况。可切换到目标城市查看当地预报。", []
    lat, lon = CITIES[event.city]
    rows = []
    for key in MUNICIPALITIES:
        name = LABELS[key]
        if name == city:
            continue
        p = CITIES[key]
        # 同样一度经差在高纬度对应的距离更短。这里用纬度余弦做局部近似，只用于筛选和排序。
        distance = math.hypot(p[0] - lat, (p[1] - lon) * math.cos(math.radians(lat)))
        if distance > 2.4:
            continue
        value = interpolate(frames[0], event, p)
        if value is not None:
            rows.append((distance, name, round(value, 3)))
    if not rows:
        return prefix + "的地图范围内没有可用的邻市数据，无法判断。", []
    # 历史只用于排除已展示的城市，所有数值重新从对应场次的格点计算。
    if MORE.fullmatch(question):
        seen = {
            name
            for t in history
            if t.topic and t.topic.day == event.day and t.topic.period == event.period
            for name in t.topic.nearby_names
        }
        rows = [r for r in rows if r[1] not in seen]
        if not rows:
            return prefix + "在图内有数据的邻市已列完。更远地点请切换城市查看。", []
    # 先限制到最近的四座城市，再按显色潜力排序，避免把远处的高分点当作邻市。
    nearest = sorted(rows)[:4]
    ranked = sorted(nearest, key=lambda r: -r[2])
    detail = "、".join(f"{name} {v:.3f}（{vividness_label(v)}）" for _, name, v in ranked)
    if ranked[0][2] < 0.05:
        summary = "显色潜力较弱"
    elif ranked[-1][2] >= 0.4:
        summary = "显色潜力都较好"
    else:
        summary = "可先关注" + ranked[0][1]
    return f"{prefix}，{summary}。{detail}。以上为区域地图插值，不能保证各地都能看到霞光。", [
        r[1] for r in ranked
    ]
