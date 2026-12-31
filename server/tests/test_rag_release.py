"""需要已安装 vector 扩展的测试库。每次只操作随机新建的 schema。"""

import asyncio
import os
from uuid import uuid4

import pytest
from sqlalchemy import text
from sqlalchemy.ext.asyncio import async_sessionmaker, create_async_engine
from sqlalchemy.schema import CreateSchema, DropSchema

from app.agent.rag import ingest, keywords, release, search
from app.db.knowledge import KnowledgeBase


def test_incremental_publish_and_rollback(tmp_path, monkeypatch):
    url = os.getenv("RAG_TEST_DATABASE_URL")
    if not url:
        pytest.skip("设置 RAG_TEST_DATABASE_URL 后运行 PostgreSQL 发布回归")

    async def exercise():
        schema = "rag_test_" + uuid4().hex
        engine = create_async_engine(
            url, connect_args={"options": f"-csearch_path={schema},public"}
        )
        try:
            async with engine.begin() as conn:
                await conn.execute(CreateSchema(schema))
                assert await conn.scalar(text("SELECT current_schema()")) == schema
                await conn.run_sync(KnowledgeBase.metadata.create_all, checkfirst=False)
            try:
                for module in (release, ingest):
                    monkeypatch.setattr(module, "engine", engine)
                    monkeypatch.setattr(module, "sessions", async_sessionmaker(engine))
                    monkeypatch.setattr(module, "KNOWLEDGE_DIR", tmp_path)

                for module in (search, keywords):
                    monkeypatch.setattr(module, "sessions", async_sessionmaker(engine))
                monkeypatch.setattr(search, "engine", engine)
                monkeypatch.setattr(keywords, "_index", None)

                # 验证入库和版本事务，避免依赖开发机的模型缓存或触发下载。
                encoded = []

                def encode(chunks):
                    encoded.extend(chunks)
                    return [[1.0 if c.title == "曝光" else -1.0] * 512 for c in chunks]

                def query_vector(query, *, local_only):
                    assert local_only
                    return [1.0] * 512

                monkeypatch.setattr(search, "encode_query", query_vector)

                async def check_visible(revision):
                    current = await release.read_release()
                    # 确保 pgvector 过滤、BM25 索引和网页发布清单始终对应同一版。
                    for mode in ("vector", "keyword", "hybrid"):
                        hits = await search.search(
                            "曝光", mode=mode, document_ids=current.document_ids, min_similarity=0.5
                        )
                        assert [hit.body for hit in hits] == [revision]
                        if mode == "hybrid":
                            assert hits[0].vector_rank == hits[0].keyword_rank == 1

                    # 第一名不达标时，应从后续合格候选补足 top_k。
                    with monkeypatch.context() as patch:
                        patch.setattr(
                            search,
                            "reciprocal_rank_fusion",
                            lambda distances, keywords: dict(reversed(list(distances.items()))),
                        )
                        hits = await search.search(
                            "曝光", top_k=1, document_ids=current.document_ids, min_similarity=0.5
                        )
                        assert [hit.body for hit in hits] == [revision]

                monkeypatch.setattr(ingest, "encode_chunks", encode)
                doc = tmp_path / "guide.md"
                doc.write_text("# 曝光\n第一版\n\n# 光圈\n光圈说明")
                assert await ingest.ingest(doc.name, line=1) == 1
                with pytest.raises(ValueError, match="完整导入"):
                    await release.initialize()
                assert await release.read_release() is None
                assert await ingest.ingest(doc.name) == 1
                assert await ingest.ingest(doc.name) == 0
                assert len(encoded) == 2
                first = await release.initialize()
                doc.write_text("# 曝光\n第二版")
                more = tmp_path / "extra.txt"
                more.write_text("补充资料")
                await ingest.ingest(doc.name)
                with pytest.raises(ValueError, match="extra.txt"):
                    await release.publish()
                assert await release.read_release() == first
                await check_visible("第一版")
                await ingest.ingest(more.name)
                second, other = await asyncio.gather(release.publish(), release.publish())
                assert second == other and second.id == first.id + 1
                assert len(second.document_ids) == 2
                assert await release.read_release(first.id) == first
                await check_visible("第二版")
                # 已发布的多份文档里只要有一份切分规则不兼容，就不能返回部分清单。
                async with engine.begin() as conn:
                    await conn.execute(
                        text(
                            "UPDATE knowledge_documents SET parser_version='old' WHERE source='extra.txt'"
                        )
                    )
                assert await release.read_release() is None
                assert await release.read_release(second.id) is None
                assert await release.read_release(first.id) == first
                with pytest.raises(ValueError, match="不兼容"):
                    await release.rollback(second.id)
                more.unlink()
                with pytest.raises(ValueError, match="撤下清单"):
                    await release.publish()
                third = await release.publish(withdraw=(more.name,))
                assert len(third.document_ids) == 1 and third.document_ids != first.document_ids
                with pytest.raises(ValueError, match="找不到"):
                    await release.rollback(999)
                assert await release.read_release() == third
                restored = await release.rollback(first.id)
                assert restored.id > third.id and restored.document_ids == first.document_ids
                assert await release.read_release() == restored
                assert await release.rollback(first.id) == restored
                await check_visible("第一版")
                assert len(encoded) == 4
            finally:
                async with engine.begin() as conn:
                    await conn.execute(DropSchema(schema, cascade=True))
        finally:
            await engine.dispose()

    asyncio.run(exercise())
