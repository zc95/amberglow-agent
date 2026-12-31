"""用自然语言检索 PostgreSQL 中的知识原文，便于单独检查检索结果。"""

import argparse
import asyncio
from dataclasses import dataclass
from time import perf_counter

from sqlalchemy import case, func, select

from app.agent.rag.chunking import PARSER_VERSION
from app.agent.rag.embeddings import MODEL_NAME, MODEL_REVISION, encode_query
from app.agent.rag.keywords import keyword_search, tokenize
from app.agent.rag.rerank import rerank
from app.db.knowledge import KnowledgeChunkRow as Chunk
from app.db.knowledge import KnowledgeDocument as Document
from app.db.session import engine, sessions

DEFAULT_TOP_K = 3
MAX_TOP_K = 20
CANDIDATE_LIMIT = 20  # 每一路召回的最大条数
MAX_QUERY_CHARS = 2048  # 分词之前限制原始长度，向量编码还会单独校验 Token 数
KEYWORD_WEIGHT = 0.6  # 向量权重为 1，降低口语提问中零散词语对排名的干扰
RRF_K = 10  # 排名平滑常数，越大越弱化相邻名次的差距
RERANK_LIMIT = 12  # 重排前保留的候选数，至少覆盖请求的 top_k
MODES = ("vector", "keyword", "hybrid", "rerank")


# 只记录实际执行的检索数量。并行查询的耗时由外层工具统一计时。
@dataclass
class RetrievalStats:
    vector: int = 0
    keyword: int = 0
    fused: int = 0
    reranked: int = 0


# 只返回排序分数、原文与可追溯的出处，不把 512 个浮点数传回应用层。
@dataclass(frozen=True)
class SearchHit:
    chunk_id: int
    document_id: int
    source: str
    section_line: int | None
    page_start: int | None
    page_end: int | None
    title: str
    body: str
    source_urls: list[str]
    # 未进入某一路的候选列表时，该路的名次和分数均为空。
    distance: float | None
    vector_rank: int | None
    keyword_rank: int | None
    keyword_score: float | None
    rrf_score: float | None
    rerank_score: float | None


# 离线验收时每个来源只取最近完整入库的兼容版本，排除仅试导了某一章的文档。
# 后续在线检索会按发布版本选择文档，避免导入过程中不同文件的新旧版本混用。
def complete_documents():
    return (
        select(Document.id)
        .join(Chunk)
        .where(
            Document.model_name == MODEL_NAME,
            Document.model_revision == MODEL_REVISION,
            Document.parser_version == PARSER_VERSION,
        )
        .group_by(Document.id)
        .having(func.count(Chunk.id) == Document.chunk_count)
        .distinct(Document.source)
        .order_by(Document.source, Document.id.desc())
    )


# 两路都返回按名次排列的 {文本块 ID: 原始分数}，不需要把文档向量读回 Python。
async def vector_search(
    query: str, document_ids: tuple[int, ...], limit: int, *, local_only: bool = False
) -> tuple[dict[int, float], list[float]]:
    vector = await asyncio.to_thread(encode_query, query, local_only=local_only)
    distance = Chunk.embedding.cosine_distance(vector)
    statement = (
        select(Chunk.id, distance)
        .where(Chunk.document_id.in_(document_ids))
        .order_by(distance, Chunk.id)
        .limit(limit)
    )
    async with sessions() as session:
        return dict((await session.execute(statement)).all()), vector


# RRF 只看名次。两路都找到同一块时累加贡献，字典中始终只保留一个 ID。
def reciprocal_rank_fusion(
    distances: dict[int, float], keywords: dict[int, float]
) -> dict[int, float]:
    scores = {}
    for ranking, weight in ((distances, 1.0), (keywords, KEYWORD_WEIGHT)):
        for rank, chunk_id in enumerate(ranking, start=1):
            scores[chunk_id] = scores.get(chunk_id, 0.0) + weight / (RRF_K + rank)
    # 同分时保持首次出现的顺序，即优先保留向量排名靠前的块。
    return dict(sorted(scores.items(), key=lambda pair: pair[1], reverse=True))


# SQL 的 IN 不保证顺序。按 ID 取回原文后，调用方再依照排名组装结果。
async def fetch_chunks(
    ids: list[int], vector: list[float] | None, min_similarity: float | None, limit: int
) -> dict[int, dict]:
    if not ids:
        return {}
    statement = (
        select(
            Chunk.id.label("chunk_id"),
            Chunk.document_id,
            Document.source,
            Chunk.section_line,
            Chunk.page_start,
            Chunk.page_end,
            Chunk.title,
            Chunk.body,
            Chunk.source_urls,
        )
        .join(Document)
        .where(Chunk.id.in_(ids))
    )
    # 两路排名都不说明绝对相关性。复用问题向量，也检查仅由 BM25 找到的候选。
    if vector is not None and min_similarity is not None:
        statement = statement.where(Chunk.embedding.cosine_distance(vector) <= 1 - min_similarity)
        # 先筛掉不相关的候选，再按融合名次截取，避免前几段被剔除后留空。
        if len(ids) > limit:
            rank = case({cid: i for i, cid in enumerate(ids)}, value=Chunk.id)
            statement = statement.order_by(rank).limit(limit)
    async with sessions() as session:
        rows = (await session.execute(statement)).mappings()
        return {row["chunk_id"]: dict(row) for row in rows}


def model_terms(query: str) -> set[str]:
    """提取疑似型号的字母数字组合，跳过纯年份和数字开头的焦距。"""
    return {
        word
        for word in tokenize(query)
        if len(word) >= 4
        and word.isascii()
        and word[0].isalpha()
        and any(c.isdigit() for c in word)
    }


async def search(
    query: str,
    top_k: int = DEFAULT_TOP_K,
    *,
    mode: str = "hybrid",
    document_ids: tuple[int, ...] | None = None,
    stats: RetrievalStats | None = None,
    min_similarity: float | None = None,
) -> list[SearchHit]:
    if engine.dialect.name != "postgresql":
        raise ValueError("知识库检索需要配置 PostgreSQL")
    if mode not in MODES:
        raise ValueError("不支持的检索模式")
    if not 1 <= top_k <= MAX_TOP_K:
        raise ValueError(f"返回条数应在 1 到 {MAX_TOP_K} 之间")
    query = query.strip()
    if not query or len(query) > MAX_QUERY_CHARS:
        raise ValueError("问题不能为空或过长")

    # 同一次查询固定一组完整文档，防止两路检索在导入期间读到不同版本。
    # 只有命令行可以读取尚未发布的文档。线上使用问答开始检索时固定的版本。
    online = document_ids is not None
    if document_ids is None:
        async with sessions() as session:
            document_ids = tuple(await session.scalars(complete_documents()))
    if not document_ids:
        return []

    # 单路模式用于对照。混合模式先多找一些，再融合去重，最后才截取前 K 条。
    distances, keywords, fused = {}, {}, {}
    vector = None
    if mode == "vector":
        distances, vector = await vector_search(query, document_ids, top_k, local_only=online)
        ranking = distances
    elif mode == "keyword":
        keywords = await keyword_search(query, document_ids, top_k)
        ranking = keywords
    else:
        (distances, vector), keywords = await asyncio.gather(
            vector_search(query, document_ids, CANDIDATE_LIMIT, local_only=online),
            keyword_search(query, document_ids, CANDIDATE_LIMIT),
        )
        fused = reciprocal_rank_fusion(distances, keywords)
        ranking = fused

    # 重排必须有选择余地，不能只拿最终要展示的 3 条交给重排模型。
    limit = max(top_k, RERANK_LIMIT) if mode == "rerank" else top_k
    candidates = list(ranking)
    terms = model_terms(query) if mode in ("hybrid", "rerank") else set()
    # 型号问题最多检查两路 40 段，按标题完整词匹配优先，同组保留 RRF 次序。
    fetch_limit = len(candidates) if terms else limit
    if min_similarity is None or vector is None:
        candidates = candidates[:fetch_limit]
    chunks = await fetch_chunks(candidates, vector, min_similarity, fetch_limit)
    ranking = [cid for cid in candidates if cid in chunks]
    if terms:
        ranking.sort(key=lambda cid: terms.isdisjoint(tokenize(chunks[cid]["title"])))
        ranking = ranking[:limit]
    reranked = {}
    if mode == "rerank" and ranking:
        passages = {cid: f"{chunks[cid]['title']}\n{chunks[cid]['body']}" for cid in ranking}
        reranked = await asyncio.to_thread(rerank, query, passages, local_only=online)
        ranking = list(reranked)

    if stats is not None:
        stats.vector, stats.keyword = len(distances), len(keywords)
        stats.fused, stats.reranked = len(fused), len(reranked)
    vector_ranks = {cid: rank for rank, cid in enumerate(distances, 1)}
    keyword_ranks = {cid: rank for rank, cid in enumerate(keywords, 1)}
    return [
        SearchHit(
            **chunks[cid],
            distance=distances.get(cid),
            vector_rank=vector_ranks.get(cid),
            keyword_rank=keyword_ranks.get(cid),
            keyword_score=keywords.get(cid),
            rrf_score=fused.get(cid),
            rerank_score=reranked.get(cid),
        )
        for cid in ranking[:top_k]
    ]


# 命令行直接展示候选原文。排名靠前也可能是相近的其他型号，需要核对标题和出处。
async def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("query", help="要检索的问题")
    parser.add_argument("--top-k", type=int, default=DEFAULT_TOP_K, help="取前几条，默认 3 条")
    parser.add_argument("--mode", choices=MODES, default="hybrid", help="默认使用混合检索")
    args = parser.parse_args()
    start = perf_counter()
    try:
        hits = await search(args.query, args.top_k, mode=args.mode)
        print(f"{args.mode} 检索耗时 {(perf_counter() - start) * 1000:.1f} ms（含首次加载）")
    except ValueError as exc:
        parser.error(str(exc))
    finally:
        await engine.dispose()

    if not hits:
        print("未找到匹配的文本块，请检查查询词和文档版本。")
    for rank, hit in enumerate(hits, 1):
        print(f"\n{rank}. {hit.title}")
        if hit.distance is not None:
            print(
                f"向量第 {hit.vector_rank} · 余弦距离 {hit.distance:.4f} · 相似度 {1 - hit.distance:.4f}"
            )
        if hit.keyword_score is not None:
            print(f"关键词第 {hit.keyword_rank} · BM25 {hit.keyword_score:.4f}")
        if hit.rrf_score is not None:
            print(f"RRF {hit.rrf_score:.6f}")
        if hit.rerank_score is not None:
            print(f"重排分数 {hit.rerank_score:.4f}")
        location = f"{hit.source}:{hit.section_line}"
        if hit.page_start is not None:
            pages = str(hit.page_start)
            if hit.page_end != hit.page_start:
                pages += f"–{hit.page_end}"
            location = f"{hit.source} · 第 {pages} 页"
        print(f"{location} · 文本块 ID {hit.chunk_id}")
        print(hit.body)
        for url in hit.source_urls:
            print(url)


if __name__ == "__main__":
    asyncio.run(main())
