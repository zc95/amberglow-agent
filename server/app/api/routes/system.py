"""健康检查只验证快照表和数据库连接。"""

from fastapi import APIRouter
from sqlalchemy import select

from app.db.models import ForecastSnapshot
from app.db.session import sessions

router = APIRouter()


@router.get("/health")
async def health():
    async with sessions() as db:
        # 即使快照表还是空的，只要能执行查询，就说明表和连接可用。
        await db.execute(select(ForecastSnapshot.id).limit(1))
    return {"ok": True}
