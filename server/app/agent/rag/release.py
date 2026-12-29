"""首次发布已完整入库的本地资料。在线问答只读发布记录，不扫描资料目录。"""

import asyncio
from dataclasses import dataclass
from hashlib import sha256

from sqlalchemy import func, select, text

from app.agent.rag.chunking import KNOWLEDGE_DIR, PARSER_VERSION
from app.agent.rag.embeddings import MODEL_NAME, MODEL_REVISION
from app.agent.rag.loader import document_paths
from app.db.knowledge import KnowledgeChunkRow as Chunk
from app.db.knowledge import KnowledgeDocument as Document
from app.db.knowledge import KnowledgeRelease, ReleaseDocument
from app.db.session import engine, sessions


@dataclass(frozen=True)
class Release:
    id: int
    document_ids: tuple[int, ...]


# 每次问答只读一次。文档行已经记录了编码模型、分词器和切分版本。
async def current_release() -> Release | None:
    if engine.dialect.name != "postgresql":
        return None
    async with sessions() as session:
        latest = select(func.max(KnowledgeRelease.id)).scalar_subquery()
        rows = (
            await session.execute(
                select(
                    ReleaseDocument.release_id,
                    Document.id,
                    Document.model_name,
                    Document.model_revision,
                )
                .join(Document)
                .where(ReleaseDocument.release_id == latest)
                .order_by(Document.source)
            )
        ).all()
    if not rows or any(
        (r.model_name, r.model_revision) != (MODEL_NAME, MODEL_REVISION) for r in rows
    ):
        return None
    return Release(rows[0].release_id, tuple(r.id for r in rows))


# 只允许初始化一次，不能用重复运行或缺失的目录意外替换线上版本。
async def initialize() -> Release:
    if engine.dialect.name != "postgresql":
        raise ValueError("知识库发布需要 PostgreSQL")
    files = {
        path.relative_to(KNOWLEDGE_DIR).as_posix(): sha256(path.read_bytes()).hexdigest()
        for path in document_paths(KNOWLEDGE_DIR)
    }
    if not files:
        raise ValueError("没有可发布的文档")
    async with sessions.begin() as session:
        await session.execute(text("LOCK TABLE knowledge_releases IN SHARE ROW EXCLUSIVE MODE"))
        if await session.scalar(select(KnowledgeRelease.id).limit(1)):
            raise ValueError("已有发布版本，本次未作修改")
        statement = (
            select(Document.source, Document.content_hash, Document.id)
            .join(Chunk)
            .where(
                Document.model_name == MODEL_NAME,
                Document.model_revision == MODEL_REVISION,
                Document.parser_version == PARSER_VERSION,
            )
            .group_by(Document.id)
            .having(func.count(Chunk.id) == Document.chunk_count)
        )
        ids = {
            name: key
            for name, digest, key in await session.execute(statement)
            if files.get(name) == digest
        }
        missing = files.keys() - ids.keys()
        if missing:
            raise ValueError(f"请先完整导入 {', '.join(sorted(missing))}")
        release = KnowledgeRelease()
        session.add(release)
        await session.flush()
        session.add_all(ReleaseDocument(release_id=release.id, document_id=i) for i in ids.values())
        return Release(release.id, tuple(ids[name] for name in sorted(ids)))


async def main() -> None:
    try:
        release = await initialize()
        print(f"知识库版本 {release.id}，已发布 {len(release.document_ids)} 份文档")
    except ValueError as exc:
        raise SystemExit(str(exc)) from exc
    finally:
        await engine.dispose()


if __name__ == "__main__":
    asyncio.run(main())
