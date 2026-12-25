"""上游请求合并与额度保护。当前部署为单进程，缓存及预算仅在进程内共享。"""

import asyncio
import time
from collections import OrderedDict, deque
from contextlib import AsyncExitStack
from datetime import datetime
from weakref import WeakValueDictionary

import httpx

from app.domain.forecast import TZ
from app.infra import runs

Point = tuple[float, float]
_calls: deque[tuple[float, int]] = deque()
_recent: OrderedDict[tuple, tuple[datetime, dict]] = OrderedDict()
_locks: WeakValueDictionary[tuple, asyncio.Lock] = WeakValueDictionary()
_pause: dict[str, float] = {}


async def reserve(request: httpx.Request):
    """现有三个预报接口均为三天、最多八变量，每点占一次。优先保留单点查询额度。"""
    if not request.url.host.endswith(".open-meteo.com"):
        return
    if request.url.path.startswith("/data/") and request.url.path.endswith("/static/meta.json"):
        return
    cost = request.url.params.get("latitude", "").count(",") + 1
    now = time.monotonic()
    while _calls and now - _calls[0][0] >= 86400:
        _calls.popleft()
    caps = (400, 3200, 7000) if cost > 4 else (520, 4200, 8800)
    if now < _pause.get(request.url.host, 0) or any(
        sum(n for t, n in _calls if now - t < seconds) + cost > limit
        for seconds, limit in zip((60, 3600, 86400), caps, strict=True)
    ):
        raise httpx.RequestError("预报请求额度保护", request=request)
    _calls.append((now, cost))


async def cooldown(response: httpx.Response):
    if response.status_code == 429 and response.request.url.path.startswith("/v1/"):
        delay = response.headers.get("Retry-After", "60")
        _pause[response.request.url.host] = time.monotonic() + (
            max(5, int(delay)) if delay.isdecimal() else 60
        )


async def points(
    client: httpx.AsyncClient,
    endpoint: str,
    params: dict,
    locations: list[Point],
    *,
    ttl: int = 3600,
    local_first: bool = False,
):
    """复用相邻区域的重叠格点，按原顺序还原。区域图返回最早取数时间，首页返回本地取数时间，缓存不过北京时间午夜。"""
    prefix = (endpoint, tuple(sorted(params.items())))
    coords = [(round(lat, 4), round(lon, 4)) for lat, lon in locations]
    batches = await runs.current(client)
    domains = runs.AIR if params.get("domains") == "cams_global" else runs.CLOUD
    # 仅串行化重叠的点。按坐标排序获取锁，避免两张区域图交叉等待。
    async with AsyncExitStack() as locks:
        for p in sorted(set(coords)):
            await locks.enter_async_context(_locks.setdefault((prefix, p), asyncio.Lock()))
        now = datetime.now(TZ)
        hit = {}
        for p in coords:
            cached = _recent.get((prefix, p))
            if cached and batches.reusable(cached[0], now, domains, ttl):
                hit[p] = cached
                _recent.move_to_end((prefix, p))
        missing = list(dict.fromkeys(p for p in coords if p not in hit))
        if missing:
            response = await client.get(
                endpoint,
                params={
                    **params,
                    "latitude": ",".join(f"{p[0]:.4f}" for p in missing),
                    "longitude": ",".join(f"{p[1]:.4f}" for p in missing),
                    "forecast_days": 3,
                    "timezone": "Asia/Shanghai",
                },
                timeout=6,
            )
            response.raise_for_status()
            rows = response.json()
            if len(missing) == 1 and isinstance(rows, dict):
                rows = [rows]
            if (
                not isinstance(rows, list)
                or len(rows) != len(missing)
                or any(
                    not isinstance(r, dict)
                    or r.get("location_id", i) != i
                    or r.get("utc_offset_seconds") != 28800
                    or not isinstance(r.get("hourly"), dict)
                    for i, r in enumerate(rows)
                )
            ):
                raise ValueError("预报网格不完整")
            for p, row in zip(missing, rows, strict=True):
                hit[p] = (now, row)
                _recent[(prefix, p)] = hit[p]
                _recent.move_to_end((prefix, p))
            while len(_recent) > 3000:
                _recent.popitem(last=False)
        stamp = hit[coords[0]][0] if local_first else min(hit[p][0] for p in coords)
        return stamp, [hit[p][1] for p in coords]
