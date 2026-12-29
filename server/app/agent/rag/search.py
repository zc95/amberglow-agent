"""用自然语言检索 PostgreSQL 中的知识原文，便于单独检查检索结果。"""

import argparse
import asyncio
from dataclasses import dataclass

from sqlalchemy import func, select

from app.agent.rag.chunking import PARSER_VERSION
from app.agent.rag.embeddings import MODEL_NAME, MODEL_REVISION, encode_query
from app.db.knowledge import KnowledgeChunkRow as Chunk
from app.db.knowledge import KnowledgeDocument as Document
from app.db.session import engine, sessions

DEFAULT_TOP_K = 3
MAX_TOP_K = 20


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
    distance: float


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


# 问题只需编码一次。将推理放到工作线程，算完后再借用数据库连接。
async def search(query: str, top_k: int = DEFAULT_TOP_K) -> list[SearchHit]:
    if engine.dialect.name != "postgresql":
        raise ValueError("向量检索需要配置 PostgreSQL 和 pgvector")
    if not 1 <= top_k <= MAX_TOP_K:
        raise ValueError(f"返回条数应在 1 到 {MAX_TOP_K} 之间")
    vector = await asyncio.to_thread(encode_query, query)

    # 这里构造的是 SQL 表达式。pgvector 在数据库里计算余弦距离，越小越相似。
    distance = Chunk.embedding.cosine_distance(vector).label("distance")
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
            distance,
        )
        .join(Document)
        .where(Chunk.document_id.in_(complete_documents()))
        .order_by(distance, Chunk.id)  # 距离相同时按 ID 排序，方便复现结果。
        .limit(top_k)
    )
    async with sessions() as session:
        result = await session.execute(statement)
        return [SearchHit(**row) for row in result.mappings()]


# 命令行直接展示候选原文。排名靠前也可能是相近的其他型号，需要核对标题和出处。
async def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("query", help="要检索的问题")
    parser.add_argument("--top-k", type=int, default=DEFAULT_TOP_K, help="取前几条，默认 3 条")
    args = parser.parse_args()
    try:
        hits = await search(args.query, args.top_k)
    except ValueError as exc:
        parser.error(str(exc))
    finally:
        await engine.dispose()

    if not hits:
        print("没有完整且版本匹配的文档，请先检查知识库导入情况。")
    for rank, hit in enumerate(hits, 1):
        print(f"\n{rank}. {hit.title}")
        print(f"余弦距离 {hit.distance:.4f} · 相似度 {1 - hit.distance:.4f}")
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
