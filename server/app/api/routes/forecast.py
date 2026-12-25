"""普通请求和流式评估共用同一份预报，示例根据当前助手配置动态生成。"""

from fastapi import APIRouter, Request

from app.agent.policy import store
from app.api.streaming import event_stream, sse
from app.core.config import settings
from app.schemas.forecast import City, Summary
from app.services import forecast as forecast_service

router = APIRouter()


# result：评估服务产出的最终结果。
def build_summary(result: dict) -> Summary:
    # 每次响应都按当前能力生成示例，复用旧快照时也能反映最新的助手配置。
    examples = store.current().policy.suggestions(
        bool(settings.deepseek_api_key.get_secret_value())
    )
    return Summary(**result, examples=examples)


# city：地点目录中已校验的城市或区县查询键。
# request：当前 HTTP 请求，可读取请求头和应用共享状态。
# refresh：主动检查更新，仍受上游缓存和额度限制。
@router.get("/evaluation/{city}")
async def evaluation(city: City, request: Request, refresh: bool = False):
    async def stream():
        # 评估阶段可以直接推送，最终快照则与普通查询共用同一个响应结构。
        async for result in forecast_service.evaluate(city, request.app.state.client, refresh):
            if "snapshot" in result:
                result = build_summary(result).model_dump(mode="json")
            yield sse(result)

    return event_stream(stream())


# city：地点目录中已校验的城市或区县查询键。
# request：当前 HTTP 请求，可读取请求头和应用共享状态。
# refresh：主动检查更新，仍受上游缓存和额度限制。
@router.get("/forecast/{city}")
async def get_forecast(city: City, request: Request, refresh: bool = False) -> Summary:
    return build_summary(await forecast_service.forecast(city, request.app.state.client, refresh))
