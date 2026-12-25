"""预报通过 SSE 依次返回阶段和最终快照。"""

from fastapi import APIRouter, Request
from fastapi.responses import StreamingResponse

from app.api.streaming import event_stream, sse
from app.schemas.forecast import City, Summary
from app.services import forecast as forecast_service

router = APIRouter()


# city：地点目录中已校验的城市或区县查询键。
# request：当前 HTTP 请求，可读取请求头和应用共享状态。
# refresh：主动检查更新，仍受上游缓存和额度限制。
@router.get(
    "/forecast/{city}",
    response_class=StreamingResponse,
    responses={200: {"content": {"text/event-stream": {"schema": {"type": "string"}}}}},
)
async def forecast(city: City, request: Request, refresh: bool = False):
    async def stream():
        # 进度事件直接推送，最终快照先校验再序列化。
        async for result in forecast_service.evaluate(city, request.app.state.client, refresh):
            if "snapshot" in result:
                result = Summary.model_validate(result).model_dump(mode="json")
            yield sse(result)

    return event_stream(stream())
