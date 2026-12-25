"""健康检查验证数据库与本地检索索引，模型状态仅反映密钥配置。"""

from fastapi import APIRouter
from sqlalchemy import select

from app.core.config import settings
from app.db.models import ForecastSnapshot
from app.db.session import sessions
from app.rag.knowledge import cards, index, search

router = APIRouter()


@router.get("/health")
async def health():
    async with sessions() as db:
        # 即使快照表还是空的，只要能执行查询，就说明表和连接可用。
        await db.execute(select(ForecastSnapshot.id).limit(1))
    return {
        "ok": True,
        "retrieval": {
            "pipeline": "BGE+BM25+RRF+BGE-Reranker",
            "cards": len(index().cards),
            "dimensions": index().vectors.shape[1],
        },
        "agent": "DeepSeek" if settings.deepseek_api_key.get_secret_value() else "规则分析",
    }


# q：当前问题文本。
@router.get("/knowledge")
def knowledge(q: str = ""):
    return search(q[:150]) if q.strip() else cards()
