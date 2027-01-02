"""预报通过 SSE 依次返回阶段和最终快照。"""

from fastapi import APIRouter, Request
from fastapi.responses import StreamingResponse

from app.api.streaming import event_stream, sse
from app.api.visitors import visit_info
from app.db.operations import request_info
from app.domain.forecast import display_vividness
from app.schemas.forecast import City, Summary
from app.services import forecast as forecast_service

router = APIRouter()


# city：地点目录中已校验的城市或区县查询键。
# request：当前 HTTP 请求，可读取请求头和应用共享状态。
@router.get(
    "/forecast/{city}",
    response_class=StreamingResponse,
    responses={200: {"content": {"text/event-stream": {"schema": {"type": "string"}}}}},
)
async def forecast(city: City, request: Request):
    ctx = request_info.get()
    if ctx:
        ctx.kind = "forecast"
        ctx.city = city
        ctx.meta.update(visit_info(request, request.headers.get("x-ag-visit", "")))
        ctx.status = "cancelled"

    async def stream():
        # 进度事件直接推送，最终快照先校验再序列化。
        async for result in forecast_service.evaluate(city, request.app.state.client):
            if "snapshot" in result:
                result = Summary.model_validate(result).model_dump(mode="json")
                if ctx:
                    ctx.status = result["status"]
                    snap = result["snapshot"]
                    ctx.meta.update(
                        snapshot=snap.get("id"),
                        stale=snap.get("stale_sources", []),
                        indices=[
                            {
                                model: display_vividness(v) if v is not None else None
                                for model, v in e["vividness_by_model"].items()
                            }
                            for e in snap["events"]
                        ],
                        index_scale=100,
                    )
            yield sse(result)

    return event_stream(stream())
