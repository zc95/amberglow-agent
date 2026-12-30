"""每个请求共享一条追踪记录。只采集固定指标，不序列化消息、参数或上游异常。"""

import asyncio
import json
import logging
from contextlib import asynccontextmanager
from contextvars import ContextVar
from dataclasses import dataclass, field
from datetime import datetime
from decimal import Decimal
from time import perf_counter
from uuid import uuid4

import httpx
from openai import APIStatusError, APITimeoutError
from sqlalchemy import Date, bindparam, text, update

from app.core.config import settings
from app.db.models import ChatSpend
from app.db.session import sessions
from app.domain.astronomy import TZ

logger = logging.getLogger("uvicorn.error.chat")


class BudgetExceeded(Exception):
    pass


@dataclass
class Trace:
    request_id: str = field(default_factory=lambda: uuid4().hex)
    start: float = field(default_factory=perf_counter)
    status: str = "cancelled"
    first_ms: int | None = None
    steps: list[dict] = field(default_factory=list)
    citations: int = 0

    def elapsed(self):
        return round((perf_counter() - self.start) * 1000)

    def record_tool(self, item):
        row = dict(
            tool=item.name,
            ms=item.elapsed_ms,
            reused=item.reused,
            status="error"
            if "error" in item.data
            else "partial"
            if item.data.get("partial")
            else "ok",
        )
        if item.retrieval:
            row["retrieval"] = {
                k: item.retrieval[k]
                for k in ("release", "vector", "keyword", "fused", "reranked", "selected")
                if k in item.retrieval
            }
        self.steps.append(row)

    def report(self):
        calls = [s for s in self.steps if "model" in s]
        known = all("cost_nano" in s for s in calls)
        return dict(
            request_id=self.request_id,
            status=self.status,
            first_ms=self.first_ms,
            total_ms=self.elapsed(),
            steps=self.steps,
            citations=self.citations,
            calls=len(calls),
            tokens=sum(s["input"] + s["output"] for s in calls) if known else None,
            cost_nano=sum(s["cost_nano"] for s in calls) if known else None,
            build=settings.app_revision,
            retries=0,
        )


current: ContextVar[Trace | None] = ContextVar("chat_trace", default=None)


# 金额统一用十亿分之一元，避免浮点舍入。未报告命中量按普通输入计。
def cost(prompt: int, output: int, cached: int = 0) -> int:
    cached = min(prompt, max(0, cached))
    return int(
        1000
        * (
            (prompt - cached) * settings.input_cny_per_million
            + cached * settings.cached_cny_per_million
            + output * settings.output_cny_per_million
        )
    )


async def reserve(day, amount, limit):
    # 同一天的并发请求通过同一行原子预扣。余额不足时连第一条记录也不会创建。
    if amount > limit:
        raise BudgetExceeded
    async with sessions.begin() as db:
        row = await db.scalar(
            text("""
            INSERT INTO chat_spend (day, nano) VALUES (:day, :amount)
            ON CONFLICT (day) DO UPDATE SET nano = chat_spend.nano + excluded.nano
            WHERE chat_spend.nano <= :remaining RETURNING nano
        """).bindparams(bindparam("day", type_=Date())),
            dict(day=day, amount=amount, remaining=limit - amount),
        )
        if row is None:
            raise BudgetExceeded


@asynccontextmanager
async def measure_model(kind, payload, output_limit):
    trace = current.get()
    day = datetime.now(TZ).date()
    # 按 UTF-8 字节数加模板余量预留，包含工具定义。未知用量、断流或崩溃均不退款。
    ceiling = cost(len(json.dumps(payload, ensure_ascii=False).encode()) + 4096, output_limit)
    if settings.environment == "production":
        await reserve(day, ceiling, int(settings.chat_daily_cny * Decimal(10**9)))
    row = dict(model=settings.deepseek_model, kind=kind, status="error")
    if trace:
        trace.steps.append(row)
    started = perf_counter()
    try:
        yield row
        row["status"] = "ok"
    except APIStatusError as exc:
        row["status"] = f"http_{exc.status_code}"
        raise
    except (TimeoutError, httpx.TimeoutException, APITimeoutError):
        row["status"] = "timeout"
        raise
    except asyncio.CancelledError:
        row["status"] = "cancelled"
        raise
    finally:
        row["ms"] = round((perf_counter() - started) * 1000)
        if settings.environment == "production" and "cost_nano" in row:
            async with sessions.begin() as db:
                await db.execute(
                    update(ChatSpend)
                    .where(ChatSpend.day == day)
                    .values(nano=ChatSpend.nano + (row["cost_nano"] - ceiling))
                )


def record_usage(row, usage):
    if usage and "input_tokens" in usage and "output_tokens" in usage:
        prompt, output = usage["input_tokens"], usage["output_tokens"]
        cached = (usage.get("input_token_details") or {}).get("cache_read", 0) or 0
        row.update(
            input=prompt, output=output, cached=cached, cost_nano=cost(prompt, output, cached)
        )
