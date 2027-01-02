"""上游请求合并与额度保护。当前部署为单进程，缓存及预算仅在进程内共享。"""

import asyncio
import logging
import math
import time
from collections import OrderedDict, deque
from collections.abc import Callable
from contextlib import AsyncExitStack, contextmanager
from contextvars import ContextVar
from datetime import datetime
from weakref import WeakValueDictionary

import httpx

from app.domain.astronomy import TZ
from app.infrastructure import runs

logger = logging.getLogger(__name__)
Point = tuple[float, float]
_calls: deque[tuple[float, int]] = deque()
_recent: OrderedDict[tuple, tuple[datetime, dict]] = OrderedDict()
_locks: WeakValueDictionary[tuple, asyncio.Lock] = WeakValueDictionary()
_pause: dict[str, float] = {}
_windows = (60, 3600, 86400)
_map_caps = (400, 3200, 7000)
# 保留原来的补采上限，为快速切换城市时的新预报和基础图留出额度。
_detail_caps = tuple(limit - 185 for limit in _map_caps)
_detail = ContextVar[int | None]("map_detail", default=None)


# 只限制当前区域图的补采任务，并发的首页和其他城市基础网格不受影响。
@contextmanager
def map_details(*, groups: int = 1, cache_only: bool = False):
    # 地名需要三组数据，按相同的点数上限补采，避免前两组用完额度后整批作废。
    now = time.monotonic()
    remaining = min(
        limit - sum(count for stamp, count in _calls if now - stamp < window)
        for window, limit in zip(_windows, _detail_caps, strict=True)
    )
    # 首屏基础图只读取已有辅助数据，连过期格点也不主动补采。
    token = _detail.set(-1 if cache_only else max(0, remaining // groups))
    try:
        yield
    finally:
        _detail.reset(token)


# 按滚动窗口计算还需要等待多久，允许刚好用完额度。
def retry_after(host: str, cost: int, caps: tuple[int, ...] = _map_caps) -> int:
    now = time.monotonic()
    delay = max(0.0, _pause.get(host, 0) - now)
    for window, limit in zip(_windows, caps, strict=True):
        total = cost
        for stamp, count in reversed(_calls):
            if now - stamp >= window:
                break
            total += count
            if total > limit:
                delay = max(delay, stamp + window - now)
                break
    return math.ceil(delay)


# request：即将发送给上游的请求，从纬度列表估算点数。
async def reserve(request: httpx.Request):
    """现有三个预报接口均为三天、最多八变量，每点占一次。优先保留单点查询额度。"""
    if not request.url.host.endswith(".open-meteo.com"):
        return
    if request.url.path.startswith("/data/") and request.url.path.endswith("/static/meta.json"):
        return
    # 多坐标合并成一次 HTTP 请求后，预算仍然按纬度列表里的点数累计。
    cost = request.url.params.get("latitude", "").count(",") + 1
    now = time.monotonic()
    while _calls and now - _calls[0][0] >= 86400:
        _calls.popleft()
    # 大批量地图查询使用较低阈值，三个位置依次对应分钟、小时和滚动 24 小时。
    caps = _map_caps if cost > 4 else (520, 4200, 8800)
    if retry_after(request.url.host, cost, caps):
        request.extensions["local_limit"] = True
        raise httpx.RequestError("预报请求额度保护", request=request)
    _calls.append((now, cost))


# response：上游 HTTP 响应，用于读取限流状态和重试间隔。
async def cooldown(response: httpx.Response):
    if response.status_code == 429 and response.request.url.path.startswith("/v1/"):
        # 优先采用上游建议的等待秒数，仅暂停触发限流的主机。
        delay = response.headers.get("Retry-After", "60")
        _pause[response.request.url.host] = time.monotonic() + (
            max(5, int(delay)) if delay.isdecimal() else 60
        )


async def fetch_points(
    client: httpx.AsyncClient, endpoint: str, params: dict, missing: list[Point]
) -> list[dict]:
    """只返回顺序与请求坐标一致的批次，避免错位读数进入缓存。"""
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
    return rows


# client：应用生命周期内复用的异步 HTTP 客户端。
# endpoint：上游服务地址，用于区分天气和空气质量请求。
# params：除坐标外的请求参数，也参与缓存键计算。
# locations：按返回顺序排列的纬度和经度对列表。
# ttl：无法确认完整批次时允许复用的最长秒数。
# local_first：首个坐标是否代表本地，决定返回哪个取数时间。
async def points(
    client: httpx.AsyncClient,
    endpoint: str,
    params: dict,
    locations: list[Point],
    *,
    ttl: int = 3600,
    local_first: bool = False,
    usable: Callable[[dict], bool] | None = None,
    complete: Callable[[dict], bool] | None = None,
    partial_ttl: int = 0,
):
    """复用相邻区域的重叠格点，按原顺序还原。区域图返回最早取数时间，首页返回本地取数时间，缓存不过北京时间午夜。"""
    # 同一坐标可能请求不同变量，先将参数排序，使键值相同且顺序不同的查询共享缓存。
    prefix = (endpoint, tuple(sorted(params.items())))
    coords = [(round(lat, 4), round(lon, 4)) for lat, lon in locations]
    batches = await runs.current(client)
    domains = runs.AIR if params.get("domains") == "cams_global" else runs.CLOUD

    def reusable(stamp: datetime, now: datetime) -> bool:
        # 近地组合预报没有单一发布批次，只按本地日期和 TTL 判断。
        if "models" in params or "domains" in params:
            return batches.reusable(stamp, now, domains, ttl)
        return stamp.date() == now.date() and 0 <= (now - stamp).total_seconds() < ttl

    async with AsyncExitStack() as locks:
        # 按固定顺序获取坐标锁，避免两个覆盖范围交叠的请求互相等待。
        for p in sorted(set(coords)):
            await locks.enter_async_context(_locks.setdefault((prefix, p), asyncio.Lock()))
        now = datetime.now(TZ)
        hit = {}
        # 预览只读缓存，部分读数也有用。能请求上游时，缺字段的格点要重新获取。
        limit = _detail.get()
        partial = {}
        for p in coords:
            cached = _recent.get((prefix, p))
            if cached and reusable(cached[0], now):
                age = (now - cached[0]).total_seconds()
                if limit == -1 or complete is None or age < partial_ttl:
                    if usable is not None and not usable(cached[1]):
                        continue
                elif not complete(cached[1]):
                    # 补采仍缺测时可返回同批次中尚有效的模式，不刷新其取数时间。
                    if partial_ttl and usable and usable(cached[1]):
                        partial[p] = cached
                    continue
                hit[p] = cached
                _recent.move_to_end((prefix, p))
        # 只向上游发送未命中的坐标，去重时保留顺序以便按位置对应返回值。
        missing = list(dict.fromkeys(p for p in coords if p not in hit))
        # 优先刷新已覆盖的整批旧格点。仅向新区域扩展时裁剪补采，不能复用过期读数。
        # 所有实际请求仍经过 reserve 的总额检查，基础云量不会被截断。
        if limit == -1:
            missing = []
        elif limit is not None and any((prefix, p) not in _recent for p in missing):
            missing = missing[:limit]
            if missing and retry_after(httpx.URL(endpoint).host, len(missing), _detail_caps):
                missing = []
        if missing:
            try:
                rows = await fetch_points(client, endpoint, params, missing)
            except (httpx.HTTPError, ValueError) as exc:
                if not hit and not partial:
                    raise
                logger.warning(
                    "grid_refresh_failed points=%d error=%s", len(missing), type(exc).__name__
                )
                missing, rows = [], []
            fetched_at = datetime.now(TZ)
            if fetched_at.date() != now.date():
                raise ValueError("格点请求跨日，需要重新请求当天预报")
            # 补查期间可能跨过有效期。只保留仍可复用的格点，不能给旧值续期。
            for cache in (hit, partial):
                for point, (stamp, _) in list(cache.items()):
                    if not reusable(stamp, fetched_at):
                        del cache[point]
            for p, row in zip(missing, rows, strict=True):
                # 缺测行不覆盖旧格点，保留其余坐标的顺序和有效数据。
                if not row["hourly"] or (usable is not None and not usable(row)):
                    continue
                hit[p] = (fetched_at, row)
                _recent[(prefix, p)] = hit[p]
                _recent.move_to_end((prefix, p))
            while len(_recent) > 3000:
                _recent.popitem(last=False)
        for p, previous in partial.items():
            hit.setdefault(p, previous)
        if not hit:
            return now, []
        stamp = (
            hit[coords[0]][0]
            if local_first and coords[0] in hit
            else min(v[0] for v in hit.values())
        )
        # 缺测行用空字典占位，避免后续坐标和读数错位。
        return stamp, [hit[p][1] if p in hit else {} for p in coords]
