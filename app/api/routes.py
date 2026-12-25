import asyncio
import json
import logging
import time
from collections import deque
from datetime import date, datetime
from typing import Annotated, Literal
from uuid import UUID, uuid4

from fastapi import APIRouter, HTTPException, Request
from fastapi.responses import StreamingResponse
from pydantic import AfterValidator, BaseModel, ConfigDict, Field
from sqlalchemy import select

from app.config import settings
from app.domain.forecast import TZ, Event, Frame, Period, Snapshot, WeatherModel
from app.domain.places import LABELS, city_key
from app.infra import atlas
from app.infra.database import Record, sessions
from app.services import forecasts
from app.services.agent import NAMES, graph
from app.services.context import QUESTION_LIMIT, Turn, select_scene, short_answers
from app.services.knowledge import cards, index, search
from app.services.policy import store

api = APIRouter(prefix="/api")
logger = logging.getLogger("uvicorn.error")
City = Annotated[str, AfterValidator(city_key)]


class Summary(BaseModel):
    snapshot: Snapshot
    examples: list[dict[str, str]] = Field(
        default_factory=lambda: store.current().policy.suggestions(
            bool(settings.deepseek_api_key.get_secret_value())
        )
    )
    status: Literal["live", "cache", "stale", "unavailable"]


class EventRef(BaseModel):
    model_config = ConfigDict(extra="forbid", str_strip_whitespace=True)
    snapshot_id: UUID
    day: date
    period: Period
    forecast_model: WeatherModel | None = None


class PriorTurn(EventRef, Turn):
    pass


class Question(EventRef):
    history: list[PriorTurn] = Field(default_factory=list, max_length=3)
    question: str = Field(min_length=1, max_length=QUESTION_LIMIT)


@api.get("/health")
async def health():
    async with sessions() as db:
        await db.execute(select(Record.id).limit(1))
    return {
        "ok": True,
        "retrieval": {
            "pipeline": "BGE+BM25+RRF+BGE-Reranker",
            "cards": len(index().cards),
            "dimensions": index().vectors.shape[1],
        },
        "agent": "DeepSeek" if settings.deepseek_api_key.get_secret_value() else "规则分析",
    }


@api.get("/knowledge")
def knowledge(q: str = ""):
    return search(q[:150]) if q.strip() else cards()


@api.get("/evaluation/{city}")
async def evaluation(city: City, request: Request, refresh: bool = False):
    async def stream():
        async for result in forecasts.evaluate(city, request.app.state.client, refresh):
            if "snapshot" in result:
                result = Summary(**result).model_dump(mode="json")
            yield sse(result)

    return StreamingResponse(
        stream(),
        media_type="text/event-stream",
        headers={"X-Accel-Buffering": "no", "Cache-Control": "no-store"},
    )


@api.get("/forecast/{city}")
async def get_forecast(city: City, request: Request, refresh: bool = False) -> Summary:
    return Summary(**await forecasts.forecast(city, request.app.state.client, refresh))


@api.get("/maps/{snapshot_id}/{kind}")
async def maps(snapshot_id: UUID, kind: Literal["cloud", "aod"], request: Request) -> list[Frame]:
    snap = await forecasts.by_id(str(snapshot_id))
    if (
        not snap
        or not snap.events
        or snap.events[0].day != datetime.now(TZ).date()
        or snap.city not in LABELS
    ):
        raise HTTPException(404, "预报已过期，请刷新预报。")
    frames = await atlas.regional(request.app.state.client, snap.city, snap.events, kind)
    if not frames:
        raise HTTPException(503, "区域图暂不可用，请稍后再试。")
    return frames


async def resolve(ref: EventRef) -> tuple[Event, list[Event]]:
    snap = await forecasts.by_id(str(ref.snapshot_id))
    if snap:
        for e in snap.events:
            if e.day == ref.day and e.period == ref.period:
                return e, snap.events
    raise HTTPException(404, "找不到对应的预报快照，请刷新预报。")


def sse(payload: dict) -> str:
    return f"data: {json.dumps(payload, ensure_ascii=False)}\n\n"


@api.post("/analysis")
async def analysis(body: Question, request: Request):
    started = time.monotonic()
    selected, events = await resolve(body)
    history = [
        Turn(question=t.question, answer=t.answer, topic=t.topic)
        for t in body.history
        if (t.snapshot_id, t.day, t.period, t.forecast_model)
        == (body.snapshot_id, body.day, body.period, body.forecast_model)
    ]
    event, issue = select_scene(selected, events, body.question, history)
    if body.forecast_model:
        event = event.for_model(body.forecast_model)
    # 独立部署的单进程全局限额，避免重复点击持续产生模型费用。
    times: deque = request.app.state.calls
    now = time.monotonic()
    while times and now - times[0] > 60:
        times.popleft()
    if len(times) >= 10:
        raise HTTPException(429, "分析请求过于频繁，请稍后再试。")
    times.append(now)
    task_id = uuid4().hex

    async def stream():
        trace = []

        def record(step: str, detail: str = "", warning: bool = False, *, method: str):
            row = {
                "step": step,
                "method": method,
                "detail": detail,
                "ms": round((time.monotonic() - started) * 1000),
                "warning": warning,
            }
            trace.append(row)
            return sse({"id": task_id, **row})

        period = "朝霞" if event.period == "morning" else "晚霞"
        yield record(
            "回看本场预报" if event.ended else "核对本场预报",
            f"{LABELS[event.city]} · {event.day:%m/%d} {period} · {event.valid_at:%H:%M}",
            method="snapshot",
        )
        try:
            async with asyncio.timeout(32):
                state = {
                    "event": event,
                    "question": body.question,
                    "history": history,
                    "scene_issue": issue,
                    "client": request.app.state.client,
                }
                count = len(state["history"])
                yield record(
                    "识别问题与场次",
                    f"关联最近 {count} 轮问答" if count else "本场新问题",
                    method="history" if count else "scene",
                )
                async for kind, item in graph.astream(state, stream_mode=["custom", "values"]):
                    if kind == "custom":
                        yield record(**item)
                    elif item.get("todo"):
                        tool = item["todo"][0]
                        info = {
                            "provenance": "数据来源、计算方法与适用范围",
                            "nearby": f"{event.forecast_model or 'ECMWF'} · 区域云量格点插值",
                            "forecast": "GFS · ECMWF IFS",
                            "direction": f"沿 {event.bearing}° 补查约 60 km",
                            "time": "太阳方位与参考拍摄时段",
                            "wind": "10 米风速",
                            "surface": "能见度、降水概率、雾与 PM2.5",
                            "shooting": item["card"]["id"]
                            if item.get("card")
                            else "拍摄方法与使用条件",
                            "knowledge": item["card"]["id"]
                            if item.get("card")
                            else "没有匹配的资料",
                        }
                        # 依据执行器实际采用的材料标记来源。仅召回候选不等于生成回答。
                        method = "tool"
                        if tool in ("knowledge", "shooting"):
                            if item.get("card"):
                                method = "rag" if item.get("explanation") else "extract"
                            else:
                                method = "advice" if tool == "shooting" else "no_evidence"
                        elif tool == "unsupported":
                            method = "boundary"
                        elif tool == "direction":
                            method = "direction"
                        yield record(NAMES[tool], info.get(tool, ""), method=method)
                    elif item.get("answers"):
                        yield record("整理回答", item["mode"], method="graph")
                        logger.info(
                            "analysis id=%s snapshot=%s mode=%s tokens=%d tools=%s elapsed=%.2f",
                            task_id,
                            body.snapshot_id,
                            item["mode"],
                            item["tokens"],
                            item["steps"],
                            time.monotonic() - now,
                        )
                        yield sse(
                            {
                                "answer": short_answers(item["answers"]),
                                "topic": None
                                if issue
                                else {
                                    "day": event.day.isoformat(),
                                    "period": event.period,
                                    **(
                                        {"nearby_names": item["nearby_names"]}
                                        if item.get("nearby_names")
                                        else {}
                                    ),
                                },
                                "trace": trace,
                                "tokens": item["tokens"] or None,
                                "elapsed_ms": round((time.monotonic() - started) * 1000),
                                "mode": item["mode"],
                                "steps": item["steps"],
                                "card": item["card"],
                            }
                        )
        except TimeoutError:
            yield sse({"error": "补查超时，基础预报仍然可用。"})
        except Exception as exc:
            logger.warning("analysis_failed id=%s type=%s", task_id, type(exc).__name__)
            yield sse({"error": "本次分析未完成，请稍后重试。"})

    return StreamingResponse(
        stream(),
        media_type="text/event-stream",
        headers={"X-Accel-Buffering": "no", "Cache-Control": "no-store"},
    )
