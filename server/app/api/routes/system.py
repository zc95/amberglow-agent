"""预报服务和知识库分别探测，知识库不可用时预报仍可运行。"""

import asyncio

from fastapi import APIRouter, HTTPException
from sqlalchemy import select

from app.agent.rag.release import read_release
from app.agent.rag.search import search
from app.core.config import settings
from app.db.models import ForecastSnapshot
from app.db.session import sessions

router = APIRouter()


@router.get("/health")
async def health():
    async with sessions() as db:
        # 即使快照表还是空的，只要能执行查询，就说明表和连接可用。
        await db.execute(select(ForecastSnapshot.id).limit(1))
    return {"ok": True}


@router.get("/health/knowledge")
async def knowledge_health():
    """独立的发布探针。实际走在线模式，不下载模型，不调用对话 API。"""
    try:
        async with asyncio.timeout(15):
            release = await read_release()
            if release and await search(
                "摄影",
                1,
                mode="rerank" if settings.rag_rerank else "hybrid",
                document_ids=release.document_ids,
            ):
                return {
                    "ok": True,
                    "release": release.id,
                    "documents": len(release.document_ids),
                    "rerank": settings.rag_rerank,
                }
    except Exception:
        pass
    raise HTTPException(503, "知识库未就绪，请检查发布清单和本地模型缓存。")
