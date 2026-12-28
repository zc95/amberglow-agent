"""拍摄助手的提问示例和多轮问答。"""

import json
from collections.abc import AsyncIterator
from contextlib import aclosing

from fastapi import APIRouter, HTTPException, Request
from openai import AsyncOpenAI

from app.api.streaming import event_stream, sse
from app.core.config import ROOT
from app.db import snapshots
from app.domain.forecast import Snapshot
from app.schemas.chat import ChatRequest
from app.services.chat import ModelError, Reply, ToolResult, stream_reply
from app.services.forecast_tool import SceneUnavailable, SnapshotExpired, select_event

router = APIRouter()

# 启动时读取固定题库，所有城市和场次共用。
_examples = json.loads((ROOT / "data/chat_examples.json").read_text(encoding="utf-8"))


# 一次返回全部示例，前端在本地换一批，无需再次请求。
@router.get("/chat/examples")
async def chat_examples() -> list[dict[str, str]]:
    return _examples


# 工具和聊天使用同一套校验规则。HTTP 状态码只由路由决定。
async def validate_scene(body: ChatRequest) -> Snapshot:
    snap = await snapshots.by_id(str(body.snapshot_id))
    try:
        select_event(snap, body.day, body.period)
    except SnapshotExpired as exc:
        raise HTTPException(404, str(exc)) from exc
    except SceneUnavailable as exc:
        raise HTTPException(422, str(exc)) from exc
    # 校验通过的快照直接给工具使用，避免再次查库或误用更新后的快照。
    return snap


# 直接用工具实际返回的日期、场次和模式展示步骤，避免模型自行描述查了哪些数据。
def forecast_step(result: ToolResult) -> dict:
    data = result.data
    failed = "error" in data
    detail = data.get("error")
    if not failed:
        period = "朝霞" if data["period"] == "morning" else "晚霞"
        detail = f"{data['city']} {data['day']} {period} · {data['forecast_model']}"
    return {
        "step": "查询预报失败" if failed else "查询预报",
        "detail": detail,
        "tool_call_id": result.call_id,
        "ms": result.elapsed_ms,
        "warning": failed,
    }


# 完成时一并返回查数步骤，刷新页面后展开历史回答仍能看到同样的记录。
def answer_payload(reply: Reply, trace: list[dict]) -> dict:
    model_ms = max(0, reply.elapsed_ms - sum(row["ms"] for row in trace))
    steps = [*trace, {"step": "生成回答", "detail": "", "ms": model_ms, "warning": False}]
    return {
        "answer": reply.text.splitlines(),
        "mode": reply.model,
        "elapsed_ms": reply.elapsed_ms,
        "tokens": reply.tokens,
        "trace": steps,
        "steps": [row["step"] for row in steps],
        "card": None,
    }


# 每次查询完成先发 step，生成正文时发 delta，最终只发一次 answer。
async def answer_events(
    client: AsyncOpenAI, body: ChatRequest, snap: Snapshot
) -> AsyncIterator[str]:
    trace = []
    try:
        # 浏览器停止接收时，及时关闭内层生成器，让它退出模型流的 async with。
        async with aclosing(stream_reply(client, body, snap)) as replies:
            async for item in replies:
                if isinstance(item, str):
                    yield sse({"delta": item})
                elif isinstance(item, ToolResult):
                    step = forecast_step(item)
                    trace.append(step)
                    yield sse(step)
                else:
                    yield sse(answer_payload(item, trace))
    # 此时已发出 SSE 响应头，不能再改 HTTP 状态码。只通知失败，不发送最终回答。
    except TimeoutError:
        yield sse({"error": "模型响应超时，请重试。"})
    except ModelError as exc:
        yield sse({"error": str(exc)})


# 路由负责接收提问，把模型调用结果转换成 HTTP 响应。
@router.post("/chat")
async def chat(body: ChatRequest, request: Request):
    client = request.app.state.model_client
    if client is None:
        raise HTTPException(503, "拍摄助手尚未配置模型密钥。")

    # 开始推流前完成校验，无效场次不请求模型。
    snap = await validate_scene(body)
    return event_stream(answer_events(client, body, snap))
