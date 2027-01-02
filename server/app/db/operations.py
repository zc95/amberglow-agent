"""运营记录独立于业务缓存。事件限量入队，在同一事务生成明细和日汇总。"""

import asyncio
import logging
import re
from contextlib import asynccontextmanager, suppress
from contextvars import ContextVar
from dataclasses import dataclass, field
from datetime import datetime
from decimal import Decimal
from uuid import uuid4

import httpx
from psycopg.types.json import Jsonb

from app.core.config import settings
from app.domain.astronomy import TZ
from app.domain.places import LABELS

logger = logging.getLogger(__name__)


@dataclass
class RequestInfo:
    rid: str = field(default_factory=lambda: uuid4().hex)
    kind: str = "api"
    city: str = ""
    status: str = ""
    meta: dict = field(default_factory=dict)
    amount: float = 0


request_info: ContextVar[RequestInfo | None] = ContextVar("request_info", default=None)
_queue: asyncio.Queue | None = None
_dropped = 0


def record(kind, name, status="ok", *, code=0, ms=0, amount=0, meta=None, visitor=""):
    global _dropped
    if _queue is None:
        return
    ctx = request_info.get()
    days = {"weather": 7, "forecast": 7, "chat": 30, "click": 7}.get(
        kind, 14 if status != "ok" else 3
    )
    try:
        _queue.put_nowait(
            dict(
                at=datetime.now(TZ).isoformat(),
                kind=kind,
                name=name,
                city=LABELS.get(ctx.city, "") if ctx else "",
                rid=ctx.rid if ctx else "",
                status=status,
                code=code,
                ms=ms,
                amount=amount,
                meta=meta or {},
                days=days,
                visitor=visitor,
            )
        )
    except asyncio.QueueFull:
        _dropped += 1
        if _dropped % 100 == 1:
            logger.warning("operations_queue_full dropped=%d", _dropped)


# 每日 UV 只保留计数，过期后无法通过汇总反查访客。
WRITE = """
WITH batch AS (
    SELECT *, (at AT TIME ZONE 'Asia/Shanghai')::date AS day
    FROM jsonb_to_recordset(%s) AS t(at timestamptz,kind text,name text,status text,
    city text,rid text,code int,ms int,amount numeric,meta jsonb,days int,visitor text)
), stored AS (
    INSERT INTO ops.events(at,kind,name,status,city,rid,code,ms,amount,meta,expires)
    SELECT at,kind,name,status,city,rid,code,ms,amount,meta,at+days*interval '24 hours' FROM batch
), uv AS (
    INSERT INTO ops.visitors SELECT DISTINCT day,visitor FROM batch
    WHERE visitor<>'' ON CONFLICT DO NOTHING RETURNING day
), samples AS (
    SELECT day,kind,name,status,city,ms,amount,meta FROM batch
    UNION ALL SELECT day,'click','visitor','ok','',0,0,'{}'::jsonb FROM uv
)
INSERT INTO ops.daily AS d
SELECT day,kind,name,status,city,count(*),sum(ms),sum(amount),
    coalesce(sum((meta->>'calls')::int),0),coalesce(sum((meta->>'input')::int),0),
    coalesce(sum((meta->>'cached')::int),0),coalesce(sum((meta->>'output')::int),0),
    count(*) FILTER(WHERE meta->>'incomplete'='true'),
    coalesce(sum((meta->>'first_ms')::int),0),count(meta->>'first_ms')
FROM samples GROUP BY day,kind,name,status,city
ON CONFLICT(day,kind,name,status,city) DO UPDATE SET
n=d.n+excluded.n, ms=d.ms+excluded.ms, amount=d.amount+excluded.amount,
calls=d.calls+excluded.calls,input=d.input+excluded.input,cached=d.cached+excluded.cached,
output=d.output+excluded.output,incomplete=d.incomplete+excluded.incomplete,
first_ms=d.first_ms+excluded.first_ms,first_n=d.first_n+excluded.first_n
"""


async def flush(pool, queue):
    global _dropped
    while not queue.empty():
        batch = [queue.get_nowait() for _ in range(min(100, queue.qsize()))]
        try:
            async with pool.connection(timeout=1) as conn:
                await conn.execute(WRITE, (Jsonb(batch),))
        except Exception as exc:
            _dropped += len(batch)
            logger.warning(
                "operations_write_failed rows=%s type=%s", len(batch), type(exc).__name__
            )


async def write_loop(pool, queue):
    while True:
        await asyncio.sleep(0.5)
        await flush(pool, queue)


async def set_state(pool, name, value):
    async with pool.connection(timeout=2) as conn:
        await conn.execute(
            """INSERT INTO ops.state VALUES (%s,now(),%s)
        ON CONFLICT(name) DO UPDATE SET at=now(),value=excluded.value""",
            (name, Jsonb(value)),
        )


async def purge(pool):
    async with pool.connection(timeout=2) as conn:
        await conn.execute(
            "DELETE FROM ops.events WHERE id IN (SELECT id FROM ops.events WHERE expires<=now() ORDER BY expires LIMIT 5000)"
        )
        await conn.execute("DELETE FROM ops.dialogues WHERE at<=now()-interval '30 days'")
        await conn.execute(
            "DELETE FROM ops.visitors WHERE day<(now() AT TIME ZONE 'Asia/Shanghai')::date-1"
        )
        await conn.execute(
            "DELETE FROM ops.daily WHERE day<(now() AT TIME ZONE 'Asia/Shanghai')::date-364"
        )


async def heartbeat(pool):
    await set_state(
        pool,
        "config",
        dict(
            budget=str(settings.chat_daily_cny),
            budget_enforced=True,
            model=settings.deepseek_model,
            production=settings.environment == "production",
            revision=settings.app_revision,
            dropped=_dropped,
        ),
    )


async def balance(pool):
    # 仅向配置为官方域名的服务查询，绝不跟随重定向。
    key = settings.deepseek_api_key.get_secret_value().strip()
    if not key or getattr(settings.deepseek_base_url, "host", None) != "api.deepseek.com":
        return
    async with httpx.AsyncClient(timeout=5) as client:
        res = await client.get(
            "https://api.deepseek.com/user/balance", headers={"Authorization": f"Bearer {key}"}
        )
        res.raise_for_status()
        data = {
            r["currency"]: str(Decimal(r["total_balance"]))
            for r in res.json()["balance_infos"]
            if r["currency"] in ("CNY", "USD")
        }
        await set_state(pool, "balance", data)


async def maintain_loop(pool):
    while True:
        for job in (purge, heartbeat, balance) if settings.operations_enabled else (purge,):
            try:
                await job(pool)
            except Exception as exc:
                logger.warning("operations_%s_failed type=%s", job.__name__, type(exc).__name__)
        await asyncio.sleep(900)


class WarningEvents(logging.Handler):
    """只提取已知事件码和异常类型，丢弃正文、地址、调用栈和其他参数。"""

    events = {
        "metadata_unavailable": 1,
        "atlas_unavailable": 2,
        "weather_unavailable": 1,
        "invalid_cloud": 1,
        "forecast_failed": None,
        "知识库检索失败": 0,
        "chat_failed": 0,
        "snapshot_cleanup_failed": 0,
        "agent_cleanup_failed": 0,
        "quota_cleanup_failed": 0,
    }

    def emit(self, item):
        if not isinstance(item.msg, str):
            return
        event = item.msg.partition(" ")[0]
        if event not in self.events:
            return
        pos = self.events[event]
        error = ""
        if pos is None and item.exc_info and item.exc_info[0]:
            error = item.exc_info[0].__name__
        elif pos is not None and isinstance(item.args, tuple) and len(item.args) > pos:
            error = item.args[pos]
        if not isinstance(error, str) or not re.fullmatch(r"[A-Za-z_]\w{0,63}", error):
            error = ""
        record(
            "system",
            "retrieval_failed" if event == "知识库检索失败" else event,
            "error" if item.levelno >= logging.ERROR else "warning",
            meta={"error": error},
        )


@asynccontextmanager
async def collector(pool):
    global _queue
    if pool is None:
        yield
        return
    queue = asyncio.Queue(maxsize=1500) if settings.operations_enabled else None
    _queue = queue
    tasks = [asyncio.create_task(maintain_loop(pool))]
    handler = WarningEvents(logging.WARNING)
    if queue:
        logging.getLogger("app").addHandler(handler)
        tasks.append(asyncio.create_task(write_loop(pool, queue)))
    try:
        yield
    finally:
        logging.getLogger("app").removeHandler(handler)
        handler.close()
        _queue = None
        for task in tasks:
            task.cancel()
        for task in tasks:
            with suppress(asyncio.CancelledError):
                await task
        if queue:
            await flush(pool, queue)


def redact(value):
    value = re.sub(
        r"(?i)(?:sk-|bearer\s+)[\w.\-]{8,}|[\w.+-]+@[\w.-]+\.[a-zA-Z]+|(?<!\d)\d{11,19}(?:[Xx])?(?!\d)",
        "[已隐藏]",
        value,
    )
    return value.replace("\x00", "")[:16000]


async def archive(conn, owner, scene, question, answer):
    ctx = request_info.get()
    if not ctx or not settings.operations_enabled or not settings.operations_archive_enabled:
        return
    # 与清空共享会话锁，保存点隔离非关键写入失败。
    try:
        async with conn.transaction():
            await conn.execute(
                """INSERT INTO ops.dialogues(rid,owner,scene,question,answer)
                VALUES(%s,%s,%s,%s,%s) ON CONFLICT(rid) DO UPDATE SET answer=excluded.answer""",
                (ctx.rid, owner, scene, redact(question), redact(answer) if answer else None),
            )
    except Exception as exc:
        logger.warning("operations_archive_failed type=%s", type(exc).__name__)
