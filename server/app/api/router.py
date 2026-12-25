"""统一挂载 API 前缀，避免业务路由依赖 Web 的部署路径。"""

from fastapi import APIRouter

from app.api.routes import analysis, forecast, maps, places, system

router = APIRouter(prefix="/api")
router.include_router(places.router)
router.include_router(maps.router)
router.include_router(system.router)
router.include_router(forecast.router)
router.include_router(analysis.router)
