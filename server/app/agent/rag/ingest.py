"""离线导入整个知识库、单份文档或指定章节。重复运行只编码并写入缺少的文本块。"""

import argparse
import asyncio

from sqlalchemy import select
from sqlalchemy.dialects.postgresql import insert

from app.agent.rag.chunking import KNOWLEDGE_DIR, PARSER_VERSION, load_chunks
from app.agent.rag.embeddings import MODEL_NAME, MODEL_REVISION, encode_chunks
from app.agent.rag.loader import document_paths
from app.db.knowledge import KnowledgeChunkRow, KnowledgeDocument
from app.db.session import engine, sessions


# 先用完整的文档版本和块序号查重，再编码缺少的块。计算向量期间不占用数据库连接。
async def ingest(source: str, line: int | None = None) -> int:
    if engine.dialect.name != "postgresql":
        raise ValueError("知识库导入需要配置 PostgreSQL")
    path = KNOWLEDGE_DIR / source
    if (
        not path.resolve().is_relative_to(KNOWLEDGE_DIR.resolve())
        or not path.is_file()
        or path.is_symlink()
    ):
        raise ValueError("请指定知识库目录内的文档")
    if line is not None and path.suffix.lower() == ".pdf":
        raise ValueError("PDF 使用页码定位，不支持 --line，请导入整份文件")
    chunks = load_chunks(path)
    version = dict(
        source=path.resolve().relative_to(KNOWLEDGE_DIR.resolve()).as_posix(),
        content_hash=chunks[0].version,
        parser_version=PARSER_VERSION,
        model_name=MODEL_NAME,
        model_revision=MODEL_REVISION,
    )
    # 序号始终按全文计算。试导某一章时仍保留它在原文中的位置。
    selected = {i: c for i, c in enumerate(chunks, 1) if line is None or c.section_line == line}
    if not selected:
        raise ValueError(f"没有从第 {line} 行开始的章节")
    document = select(KnowledgeDocument.id).filter_by(**version)
    async with sessions() as session:
        existing = await session.scalars(
            select(KnowledgeChunkRow.ordinal).where(
                KnowledgeChunkRow.document_id == document.scalar_subquery()
            )
        )
        for ordinal in existing:
            selected.pop(ordinal, None)
    if not selected:
        return 0

    vectors = encode_chunks(list(selected.values()))
    # 文档与块在同一事务写入。并发导入同一版本时，唯一约束防止重复记录。
    async with sessions.begin() as session:
        await session.execute(
            insert(KnowledgeDocument)
            .values(**version, chunk_count=len(chunks))
            .on_conflict_do_nothing(constraint="uq_knowledge_document_version")
        )
        document_id = await session.scalar(document)
        rows = [
            dict(
                document_id=document_id,
                ordinal=ordinal,
                part=c.part,
                title=c.title,
                section_line=c.section_line,
                page_start=c.page_start,
                page_end=c.page_end,
                body=c.text,
                source_urls=list(c.references),
                embedding=vector,
            )
            for (ordinal, c), vector in zip(selected.items(), vectors, strict=True)
        ]
        inserted = await session.scalars(
            insert(KnowledgeChunkRow)
            .values(rows)
            .on_conflict_do_nothing(constraint="uq_knowledge_chunk_position")
            .returning(KnowledgeChunkRow.id)
        )
        return len(inserted.all())


# 复用单文件导入的版本检查和事务。失败时指出文件，修复后重跑可复用之前成功的部分。
async def ingest_all() -> None:
    files = list(document_paths(KNOWLEDGE_DIR))
    if not files:
        raise ValueError("知识库目录中没有可导入的文档，请检查目录和文件格式")

    total = 0
    for file in files:
        # 保留子目录路径，避免不同目录下的同名文件被当作同一份资料。
        source = file.relative_to(KNOWLEDGE_DIR).as_posix()
        try:
            count = await ingest(source)
        except Exception as exc:
            exc.add_note(f"导入 {source} 失败，之前已提交的文档仍然保留")
            raise
        total += count
        print(f"{source} 新增 {count} 个文本块")
    print(f"共处理 {len(files)} 份文档，新增 {total} 个文本块")


# 仅在显式运行命令时导入。服务启动和聊天请求不会触发写库。
async def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    target = parser.add_mutually_exclusive_group(required=True)
    target.add_argument("source", nargs="?", help="知识库内的相对文件路径")
    target.add_argument("--all", action="store_true", help="递归导入整个知识库")
    parser.add_argument("--line", type=int, help="仅导入从此行开始的章节，行号从 1 开始")
    args = parser.parse_args()
    if args.all and args.line is not None:
        parser.error("--line 只能与单份文档一起使用")
    try:
        if args.all:
            await ingest_all()
            return
        count = await ingest(args.source, args.line)
        print(f"{args.source} 新增 {count} 个文本块")
    except ValueError as exc:
        parser.error(str(exc))
    finally:
        await engine.dispose()


if __name__ == "__main__":
    asyncio.run(main())
