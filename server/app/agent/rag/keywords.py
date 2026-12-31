"""给小型知识库建立可复用的 BM25 关键词索引。"""

import asyncio
import re
from dataclasses import dataclass
from unicodedata import normalize

from rank_bm25 import BM25Plus
from sqlalchemy import select

from app.db.knowledge import KnowledgeChunkRow as Chunk
from app.db.session import sessions


# 问题和文档使用相同规则。型号、英文缩写按完整单词匹配，中文取相邻两个字。
# 例如「Ａ０６５ 拍摄花朵」得到 a065、拍摄、摄花、花朵，无需维护摄影词表。
def tokenize(text: str) -> list[str]:
    text = normalize("NFKC", text).casefold()
    terms = []
    for word in re.findall(r"[a-z0-9]+|[\u3400-\u9fff]+", text):
        if word.isascii() or len(word) == 1:
            terms.append(word)
        else:
            terms.extend(word[i : i + 2] for i in range(len(word) - 1))
    return terms


@dataclass(frozen=True)
class KeywordIndex:
    document_ids: tuple[int, ...]
    chunk_ids: list[int]
    model: BM25Plus


# 只保存当前文档版本的索引。文档内容、切分规则或模型变化都会产生新的文档 ID。
_index: KeywordIndex | None = None


def build_index(document_ids: tuple[int, ...], rows) -> KeywordIndex | None:
    chunk_ids, corpus = [], []
    for chunk_id, title, body in rows:
        terms = tokenize(title) + tokenize(body)
        if terms:
            chunk_ids.append(chunk_id)
            corpus.append(terms)
    if not corpus:
        return None
    # delta 设为 0，未命中任何词的文本块得 0 分，不让它们混进候选列表。
    return KeywordIndex(document_ids, chunk_ids, BM25Plus(corpus, delta=0))


# BM25 结合词频、词在全库中的稀有程度和段落长度打分。分数越大越相关。
def score(index: KeywordIndex, terms: list[str], limit: int) -> dict[int, float]:
    scores = index.model.get_scores(terms)
    matches = [(cid, float(s)) for cid, s in zip(index.chunk_ids, scores, strict=True) if s > 0]
    # 建索引时按 ID 升序，稳定排序保证同分结果可以复现。
    matches.sort(key=lambda item: item[1], reverse=True)
    return dict(matches[:limit])


_build_lock = asyncio.Lock()


async def get_index(document_ids: tuple[int, ...]) -> KeywordIndex | None:
    global _index
    if _index is not None and _index.document_ids == document_ids:
        return _index
    async with _build_lock:
        if _index is not None and _index.document_ids == document_ids:
            return _index
        statement = (
            select(Chunk.id, Chunk.title, Chunk.body)
            .where(Chunk.document_id.in_(document_ids))
            .order_by(Chunk.id)
        )
        async with sessions() as session:
            rows = (await session.execute(statement)).all()
        _index = await asyncio.to_thread(build_index, document_ids, rows)
        return _index


async def keyword_search(query: str, document_ids: tuple[int, ...], limit: int) -> dict[int, float]:
    terms = list(dict.fromkeys(tokenize(query)))
    if not terms or not document_ids:
        return {}

    # 在局部变量里持有本次快照。其他请求更新缓存时，不会改变本次参与排名的文档。
    index = await get_index(document_ids)
    if index is None:
        return {}
    return await asyncio.to_thread(score, index, terms, limit)
