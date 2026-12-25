"""按实际发布进度复用预报。全站共享一次检查，闲置时不轮询。"""

import asyncio
import logging
import time
from dataclasses import dataclass
from datetime import datetime

import httpx

from app.domain.astronomy import TZ

logger = logging.getLogger(__name__)
POLL = 600
# Open-Meteo 由多个镜像分发，官方建议在可用时间后留出十分钟。
SYNC_DELAY = 600
GFS = ("ncep_gfs013", "ncep_gfs025")
CLOUD = (*GFS, "ecmwf_ifs025")
AIR = ("cams_global",)
DOMAINS = (*CLOUD, *AIR)
BASE = "https://api.open-meteo.com/data/"


@dataclass(frozen=True)
class Run:
    initial: int
    available: int
    interval: int

    @property
    def ready(self) -> int:
        return self.available + SYNC_DELAY


@dataclass(frozen=True)
class Batches:
    models: dict[str, Run]

    # domains：当前数据依赖的上游模式标识集合。
    def boundary(self, domains: tuple[str, ...]) -> int | None:
        if not all(key in self.models for key in domains):
            return None
        # 只要一套模式有新批次，旧的联合结果就要重新检查，因此取最晚就绪时间。
        return max(self.models[key].ready for key in domains)

    # stamp：上次成功取数的时间，缺失时不能复用。
    # now：用于判断日期和缓存时效的当前时间。
    # domains：当前数据依赖的上游模式标识集合。
    # ttl：无法确认完整批次时允许复用的最长秒数。
    def reusable(
        self, stamp: datetime | None, now: datetime, domains: tuple[str, ...], ttl: int
    ) -> bool:
        if stamp is None or stamp.astimezone(TZ).date() != now.date() or stamp > now:
            return False
        boundary = self.boundary(domains)
        # 当批次不可确认时仅接受短期缓存。禁止沿用昨天开始的三天预报窗口。
        if boundary is None:
            # 其余来源缺报也不能掩盖已确认的新批次。
            if any(self.models[k].ready > stamp.timestamp() for k in domains if k in self.models):
                return False
            return (now - stamp).total_seconds() < ttl
        return stamp.timestamp() >= boundary

    # cloud_at：分层云量实际获取时间。
    # air_at：空气质量实际获取时间，未取得时为空。
    def references(self, cloud_at: datetime, air_at: datetime | None) -> dict[str, datetime]:
        refs = {}
        for name, group, stamp in (
            ("GFS", GFS, cloud_at),
            ("ECMWF", ("ecmwf_ifs025",), cloud_at),
            ("CAMS", AIR, air_at),
        ):
            boundary = self.boundary(group)
            if boundary and stamp and stamp.timestamp() >= boundary:
                refs[name] = datetime.fromtimestamp(self.models[group[0]].initial, TZ)
        return refs


class Monitor:
    def __init__(self):
        self.lock = asyncio.Lock()
        self.next_check = 0.0
        self.latest: dict[str, Run] = {}
        self.confirmed: dict[str, Run] = {}

    # client：应用生命周期内复用的异步 HTTP 客户端。
    # domain：上游模式在元数据服务中的标识。
    async def read(self, client: httpx.AsyncClient, domain: str) -> Run | None:
        try:
            async with asyncio.timeout(2.5):
                response = await client.get(f"{BASE}{domain}/static/meta.json")
                response.raise_for_status()
                data = response.json()
                run = Run(
                    data["last_run_initialisation_time"],
                    data["last_run_availability_time"],
                    data["update_interval_seconds"],
                )
                if (
                    not all(type(x) is int for x in (run.initial, run.available, run.interval))
                    or not 0 < run.initial <= run.available <= time.time() + 60
                    or not 600 <= run.interval <= 86400
                ):
                    raise ValueError("无效的模式时间")
                return run
        except (httpx.HTTPError, TimeoutError, ValueError, TypeError, KeyError) as exc:
            logger.warning("metadata_unavailable domain=%s error=%s", domain, type(exc).__name__)
            return None

    # client：应用生命周期内复用的异步 HTTP 客户端。
    async def current(self, client: httpx.AsyncClient) -> Batches:
        async with self.lock:
            if time.monotonic() >= self.next_check:
                rows = await asyncio.gather(*(self.read(client, d) for d in DOMAINS))
                self.latest = {d: r for d, r in zip(DOMAINS, rows, strict=True) if r}
                self.next_check = time.monotonic() + POLL
            now = time.time()
            ready = {}
            # gfs_global 混合两个分辨率，待两套发布完整后再一起切换。
            for group in (GFS, ("ecmwf_ifs025",), AIR):
                if not all(key in self.latest for key in group):
                    continue
                items = [self.latest[k] for k in group]
                past = self.confirmed.get(group[0])
                # 忽略镜像回退或同批次可用时间的微小差异。
                if all(
                    item.ready <= now and item.initial == items[0].initial for item in items
                ) and (not past or items[0].initial > past.initial):
                    self.confirmed.update({k: self.latest[k] for k in group})
                if all(
                    k in self.confirmed
                    and now - self.confirmed[k].available < 2 * self.confirmed[k].interval
                    for k in group
                ):
                    ready.update({k: self.confirmed[k] for k in group})
            return Batches(ready)


current = Monitor().current
