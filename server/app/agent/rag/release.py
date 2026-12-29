"""检查、发布和回滚知识库。默认只允许首次发布。在线问答只读发布记录，不扫描资料目录。"""

import argparse
import asyncio
from dataclasses import dataclass
from hashlib import sha256

from sqlalchemy import func, select, text
from sqlalchemy.ext.asyncio import AsyncSession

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
async def read_release(version: int | None = None) -> Release | None:
    if engine.dialect.name != "postgresql":
        return None
    async with sessions() as session:
        target = (
            version
            if version is not None
            else select(func.max(KnowledgeRelease.id)).scalar_subquery()
        )
        rows = (
            await session.execute(
                select(
                    ReleaseDocument.release_id,
                    Document.id,
                    Document.model_name,
                    Document.model_revision,
                    Document.parser_version,
                )
                .join(Document)
                .where(ReleaseDocument.release_id == target)
                .order_by(Document.source)
            )
        ).all()
    if not rows or any(
        (r.model_name, r.model_revision, r.parser_version)
        != (MODEL_NAME, MODEL_REVISION, PARSER_VERSION)
        for r in rows
    ):
        return None
    return Release(rows[0].release_id, tuple(r.id for r in rows))


# 只读文件内容算哈希。不根据文件时间猜测变化，也不重新切分、编码。
def local_files() -> dict[str, str]:
    if engine.dialect.name != "postgresql":
        raise ValueError("知识库发布需要 PostgreSQL")
    files = {
        path.relative_to(KNOWLEDGE_DIR).as_posix(): sha256(path.read_bytes()).hexdigest()
        for path in document_paths(KNOWLEDGE_DIR)
    }
    if not files:
        raise ValueError("没有可发布的文档，请检查知识库目录")
    return files


# 同一文件可能已有多个版本。只接受内容、切分规则、模型都匹配且文本块齐全的那一版。
async def ready_documents(session: AsyncSession, files: dict[str, str]) -> dict[str, int]:
    statement = (
        select(Document.source, Document.content_hash, Document.id)
        .join(Chunk)
        .where(
            Document.content_hash.in_(set(files.values())),
            Document.model_name == MODEL_NAME,
            Document.model_revision == MODEL_REVISION,
            Document.parser_version == PARSER_VERSION,
        )
        .group_by(Document.id)
        .having(func.count(Chunk.id) == Document.chunk_count)
    )
    return {
        name: key
        for name, digest, key in await session.execute(statement)
        if files.get(name) == digest
    }


async def manifest(session: AsyncSession, version: int | None) -> dict[str, int]:
    if version is None:
        return {}
    statement = (
        select(Document.source, Document.id)
        .join(ReleaseDocument)
        .where(ReleaseDocument.release_id == version)
    )
    return dict((await session.execute(statement)).all())


# 对比三份清单：磁盘文件、完整入库的文档版本、当前发布版引用的文档版本。
async def check_changes() -> None:
    files = local_files()
    async with sessions.begin() as session:
        # 多次查询共用同一个只读快照，检查期间即使有人发布也不会读到混合状态。
        await session.execute(text("SET TRANSACTION ISOLATION LEVEL REPEATABLE READ, READ ONLY"))
        version = await session.scalar(select(func.max(KnowledgeRelease.id)))
        published = await manifest(session, version)
        ready = await ready_documents(session, files)

    label = f"v{version}" if version else "未发布"
    print(f"当前版本 {label} · 已发布 {len(published)} 份 · 本地 {len(files)} 份")
    unchanged = 0
    for name in sorted(files):
        if name in ready and ready[name] == published.get(name):
            unchanged += 1
            continue
        change = "更新" if name in published else "新增"
        state = "已入库，待发布" if name in ready else "待完整导入"
        print(f"{change} · {state} · {name}")
    for name in sorted(published.keys() - files.keys()):
        print(f"本地缺失 · 仍在发布中 · {name}")
    print(f"未变化 {unchanged} 份。本次仅检查，未写入数据库。")


# 同时只允许一个发布者写清单。普通检索仍可读到上一版，提交后才会看到整份新版。
async def lock_current(session: AsyncSession) -> int | None:
    await session.execute(text("LOCK TABLE knowledge_releases IN SHARE ROW EXCLUSIVE MODE"))
    return await session.scalar(select(func.max(KnowledgeRelease.id)))


async def save_release(
    session: AsyncSession, version: int | None, previous: dict[str, int], ids: dict[str, int]
) -> Release:
    ordered = tuple(ids[name] for name in sorted(ids))
    if version is not None and ids == previous:
        return Release(version, ordered)
    release = KnowledgeRelease()
    session.add(release)
    await session.flush()
    session.add_all(ReleaseDocument(release_id=release.id, document_id=i) for i in ids.values())
    return Release(release.id, ordered)


async def publish(*, initial: bool = False, withdraw: tuple[str, ...] = ()) -> Release:
    files = local_files()
    async with sessions.begin() as session:
        version = await lock_current(session)
        if initial and version is not None:
            raise ValueError("已有发布版本，本次未作修改")
        previous = await manifest(session, version)
        # 缺失可能只是目录挂载错误。必须逐个指明要撤下的相对路径。
        removed = previous.keys() - files.keys()
        if removed != set(withdraw):
            paths = ", ".join(sorted(removed)) or "无"
            raise ValueError(f"撤下清单与本地缺失文件不一致。请核对：{paths}")
        ids = await ready_documents(session, files)
        missing = files.keys() - ids.keys()
        if missing:
            raise ValueError(f"请先完整导入 {', '.join(sorted(missing))}")
        return await save_release(session, version, previous, ids)


async def initialize() -> Release:
    return await publish(initial=True)


# 回滚只复用历史文档 ID，保留所有发布记录，不依赖本地文件，也不重新算向量。
async def rollback(target: int) -> Release:
    if engine.dialect.name != "postgresql":
        raise ValueError("知识库回滚需要 PostgreSQL")
    async with sessions.begin() as session:
        version = await lock_current(session)
        ids = await manifest(session, target)
        if not ids:
            raise ValueError(f"找不到可回滚的版本 v{target}")
        hashes = select(Document.source, Document.content_hash).where(Document.id.in_(ids.values()))
        files = dict((await session.execute(hashes)).all())
        if await ready_documents(session, files) != ids:
            raise ValueError("历史资料不完整或切分、向量模型版本不兼容，无法回滚")
        previous = await manifest(session, version)
        return await save_release(session, version, previous, ids)


async def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    action = parser.add_mutually_exclusive_group()
    action.add_argument("--check", action="store_true", help="只读核对本地、入库与发布版本")
    action.add_argument("--publish", action="store_true", help="发布已完整导入的本地版本")
    action.add_argument("--rollback", type=int, metavar="ID", help="恢复指定版本的发布清单")
    parser.add_argument("--withdraw", action="append", default=[], help="随发布撤下的文件，可重复")
    args = parser.parse_args()
    if args.withdraw and not args.publish:
        parser.error("--withdraw 需与 --publish 一起使用")
    try:
        if args.check:
            await check_changes()
            return
        if args.rollback is not None:
            release = await rollback(args.rollback)
        elif args.publish:
            release = await publish(withdraw=tuple(args.withdraw))
        else:
            release = await initialize()
        print(f"当前版本 v{release.id} · 已发布 {len(release.document_ids)} 份文档")
    except ValueError as exc:
        raise SystemExit(str(exc)) from exc
    finally:
        await engine.dispose()


if __name__ == "__main__":
    asyncio.run(main())
