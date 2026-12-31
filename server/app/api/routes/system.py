"""预报服务和知识库分别探测，知识库不可用时预报仍可运行。"""

import asyncio
from time import monotonic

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


_probe_lock = asyncio.Lock()
_probe_cache: tuple[tuple, float, bool] | None = None


async def probe(release, rerank: bool) -> bool:
    global _probe_cache
    key = (release.id, release.document_ids, rerank)
    async with _probe_lock:
        if _probe_cache and _probe_cache[0] == key and monotonic() < _probe_cache[1]:
            return _probe_cache[2]
        try:
            async with asyncio.timeout(14):
                ok = bool(
                    await search(
                        "摄影",
                        1,
                        mode="rerank" if rerank else "hybrid",
                        document_ids=release.document_ids,
                    )
                )
        except Exception:
            ok = False
        _probe_cache = (key, monotonic() + (30 if ok else 3), ok)
        return ok


@router.get("/health/knowledge")
async def knowledge_health():
    """每次核对发布版本，仅缓存同一版本的在线检索探测。不下载模型或调用对话 API。"""
    try:
        async with asyncio.timeout(15):
            release = await read_release()
            if release and await probe(release, settings.rag_rerank):
                return {
                    "ok": True,
                    "release": release.id,
                    "documents": len(release.document_ids),
                    "rerank": settings.rag_rerank,
                }
    except Exception:
        pass
    raise HTTPException(503, "知识库未就绪，请检查发布清单和本地模型缓存。")
