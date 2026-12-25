"""组装拍摄助手的进度事件和最终答复。HTTP 层负责 SSE 编码。"""

import asyncio
import logging
import time
from collections.abc import AsyncIterator
from uuid import uuid4

import httpx

from app.agent.contracts import NAMES
from app.agent.graph import graph
from app.agent.memory import Turn, select_scene, short_answers
from app.domain.forecast import Event
from app.domain.places import LABELS
from app.schemas.analysis import Question

logger = logging.getLogger("uvicorn.error")


# body：经校验的问题、场次引用和最近问答。
# selected：页面选中的默认场次，追问可以指向其他场次。
# events：当前快照内按日期和早晚排列的场次。
def prepare_analysis(
    body: Question, selected: Event, events: list[Event]
) -> tuple[Event, list[Turn], str | None]:
    # 即便客户端复用了旧对话，也只接受与当前请求同快照、同场次、同模式的记录。
    history = [
        Turn(question=t.question, answer=t.answer, topic=t.topic)
        for t in body.history
        if (t.snapshot_id, t.day, t.period, t.forecast_model)
        == (body.snapshot_id, body.day, body.period, body.forecast_model)
    ]
    # 追问可能切换到另一个场次。先确定日期和早晚，再应用用户选择的预报模式。
    event, issue = select_scene(selected, events, body.question, history)
    if body.forecast_model:
        event = event.for_model(body.forecast_model)
    return event, history, issue


# body：经校验的问题、场次引用和最近问答。
# event：本次计算或回答所依据的预报场次。
# history：通过场次与模式校验的近期问答摘要。
# issue：场次无法匹配时的原因，正常时为空。
# client：应用生命周期内复用的异步 HTTP 客户端。
# started：请求进入接口时的单调时钟秒数，用于计算总耗时。
# accepted_at：通过场次校验后记录的单调时钟秒数，用于统计处理耗时。
async def analysis_events(
    body: Question,
    event: Event,
    history: list[Turn],
    issue: str | None,
    client: httpx.AsyncClient,
    started: float,
    accepted_at: float,
) -> AsyncIterator[dict]:
    task_id = uuid4().hex

    trace = []

    # 流式进度与最终回放共用一份事件。ms 是从请求开始累计的耗时。
    # step：前端展示的处理步骤名称。
    # detail：当前步骤的补充信息。
    # warning：是否需要以警告样式展示。
    # method：标识实际处理方式，供前端区分工具、检索和生成。
    def record(step: str, detail: str = "", warning: bool = False, *, method: str):
        row = {
            "step": step,
            "method": method,
            "detail": detail,
            "ms": round((time.monotonic() - started) * 1000),
            "warning": warning,
        }
        trace.append(row)
        return {"id": task_id, **row}

    period = "朝霞" if event.period == "morning" else "晚霞"
    yield record(
        "回看本场预报" if event.ended else "核对本场预报",
        f"{LABELS[event.city]} · {event.day:%m/%d} {period} · {event.valid_at:%H:%M}",
        method="snapshot",
    )
    try:
        # 给整轮规划和工具执行共用一份时间预算，避免多个慢工具逐次累加超时。
        async with asyncio.timeout(32):
            state = {
                "event": event,
                "question": body.question,
                "history": history,
                "scene_issue": issue,
                "client": client,
            }
            count = len(state["history"])
            yield record(
                "识别问题与场次",
                f"关联最近 {count} 轮问答" if count else "本场新问题",
                method="history" if count else "scene",
            )
            async for kind, item in graph.astream(state, stream_mode=["custom", "values"]):
                # custom 来自节点主动上报的进度，其余分支读取图状态中的下一步动作或最终答案。
                if kind == "custom":
                    yield record(**item)
                # 工具队列的第一项即将执行，此处只构造进度提示，执行结果由后续状态提供。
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
                        "knowledge": item["card"]["id"] if item.get("card") else "没有匹配的资料",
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
                # 队列已清空，汇总最终答案和可再次引用的场次信息。
                elif item.get("answers"):
                    yield record("整理回答", item["mode"], method="graph")
                    logger.info(
                        "analysis id=%s snapshot=%s mode=%s tokens=%d tools=%s elapsed=%.2f",
                        task_id,
                        body.snapshot_id,
                        item["mode"],
                        item["tokens"],
                        item["steps"],
                        time.monotonic() - accepted_at,
                    )
                    yield {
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
    except TimeoutError:
        yield {"error": "补查超时，基础预报仍然可用。"}
    except Exception as exc:
        logger.warning("analysis_failed id=%s type=%s", task_id, type(exc).__name__)
        yield {"error": "本次分析未完成，请稍后重试。"}
