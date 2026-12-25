"""先校验快照与请求额度，再打开事件流，便于客户端区分 HTTP 错误和执行中断。"""

import time
from collections import deque

from fastapi import APIRouter, HTTPException, Request

from app.api.streaming import event_stream, sse
from app.db import snapshots
from app.domain.forecast import Event
from app.schemas.analysis import EventRef, Question
from app.services.analysis import analysis_events, prepare_analysis

router = APIRouter()


# ref：来自客户端的快照编号、日期和时段。
async def resolve(ref: EventRef) -> tuple[Event, list[Event]]:
    # 以用户提问时的快照为准，新一轮预报不能覆盖旧对话的场次。
    snap = await snapshots.by_id(str(ref.snapshot_id))
    if snap:
        for e in snap.events:
            if e.day == ref.day and e.period == ref.period:
                return e, snap.events
    raise HTTPException(404, "找不到对应的预报快照，请刷新预报。")


# body：经校验的问题、场次引用和最近问答。
# request：当前 HTTP 请求，可读取请求头和应用共享状态。
@router.post("/analysis")
async def analysis(body: Question, request: Request):
    started = time.monotonic()
    selected, events = await resolve(body)
    event, history, issue = prepare_analysis(body, selected, events)
    # 独立部署的单进程全局限额，避免重复点击持续产生模型费用。
    # 使用单调时钟统计最近一分钟的请求，避免系统时间校准干扰限流。
    times: deque = request.app.state.calls
    accepted_at = time.monotonic()
    while times and accepted_at - times[0] > 60:
        times.popleft()
    if len(times) >= 10:
        raise HTTPException(429, "分析请求过于频繁，请稍后再试。")
    times.append(accepted_at)

    stream = analysis_events(
        body, event, history, issue, request.app.state.client, started, accepted_at
    )
    return event_stream(sse(payload) async for payload in stream)
