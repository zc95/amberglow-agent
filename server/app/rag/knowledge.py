"""按本地知识卡切分。仅公开原始来源地址，不允许模型生成链接。"""

import asyncio
import re
from functools import cache

from app.core.config import ROOT
from app.rag.bge import BGE
from app.rag.model_registry import prepare
from app.rag.retrieval import HybridIndex


@cache
def cards() -> list[dict]:
    content = (ROOT / "data" / "photography_weather.md").read_text()
    result = []
    for chunk in re.split(r"(?m)^### ", content):
        match = re.match(r"(WX-\d+) (.+)", chunk)
        if not match:
            continue
        # 每张卡以三级标题开头，正文按加粗字段名取值。新增卡片要保持字段名和单行格式。
        fields = dict(re.findall(r"\*\*(\w+)\*\*\s*([^\n]+)", chunk))
        result.append(
            {
                "id": match[1],
                "title": match[2],
                "questions": fields["常见问法"],
                "answer": fields["回答"],
                "limit": fields["使用边界"],
                "sources": [
                    {"title": t, "url": url}
                    for t, url in re.findall(r"\[([^\]]+)\]\((https://[^\s)]+)\)", fields["来源"])
                ],
            }
        )
    return result


@cache
def index() -> HybridIndex:
    # 进程首次建立索引时验证模型。卡片和索引均有缓存，修改知识库后需重启服务。
    prepare()
    return HybridIndex(cards(), BGE())


# question：需要查找相关知识卡的自然语言问题。
def search(question: str) -> list[dict]:
    text = question.strip()
    if not text:
        return []
    engine = index()
    return [hit.card for hit in engine.rerank(text, engine.recall(text))]


# question：经过意图处理后送入检索器的问题。
# writer：将节点执行进度发回事件流的回调。
async def retrieve(question: str, writer) -> list[dict]:
    """推理放入工作线程，流式进度仍在主事件循环发布。"""
    engine = index()
    writer(
        {
            "step": "检索摄影气象知识",
            "method": "hybrid",
            "detail": f"BGE {engine.vectors.shape[1]} 维向量 · BM25 词项召回",
        }
    )
    candidates = await asyncio.to_thread(engine.recall, question)
    writer(
        {
            "step": "融合候选并重排",
            "method": "rerank",
            "detail": f"向量 {len(candidates.dense)} · BM25 {len(candidates.sparse)} · RRF 选取 {len(candidates.fused)} 张 · BGE 问法与全文重排",
        }
    )
    hits = await asyncio.to_thread(engine.rerank, question, candidates)
    writer(
        {
            "step": "检查知识相关性",
            "method": "relevance",
            "detail": " · ".join(hit.card["id"] for hit in hits) or "没有足够相关的资料",
        }
    )
    return [hit.card for hit in hits]
