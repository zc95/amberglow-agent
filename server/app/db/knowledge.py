"""知识库使用独立的 PostgreSQL 元数据，SQLite 只维护基础业务表。"""

from datetime import datetime

from pgvector.sqlalchemy import VECTOR
from sqlalchemy import (
    JSON,
    CheckConstraint,
    DateTime,
    ForeignKey,
    String,
    UniqueConstraint,
    func,
)
from sqlalchemy.orm import DeclarativeBase, Mapped, mapped_column


class KnowledgeBase(DeclarativeBase):
    pass


# 一行代表一份文档在特定切分规则和向量模型下的版本。更新时保留旧版本。
class KnowledgeDocument(KnowledgeBase):
    __tablename__ = "knowledge_documents"
    __table_args__ = (
        UniqueConstraint(
            "source",
            "content_hash",
            "parser_version",
            "model_name",
            "model_revision",
            name="uq_knowledge_document_version",
        ),
        CheckConstraint("chunk_count > 0"),
    )

    id: Mapped[int] = mapped_column(primary_key=True)
    source: Mapped[str]
    content_hash: Mapped[str] = mapped_column(String(64))
    parser_version: Mapped[str]
    model_name: Mapped[str]
    model_revision: Mapped[str]
    # 整份文档应有的块数。试导一个章节时不能把整份文档标为已完成。
    chunk_count: Mapped[int]
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())


# 一行对应一个可检索的文本块。保留原文与出处，方便检索后展示引用。
class KnowledgeChunkRow(KnowledgeBase):
    __tablename__ = "knowledge_chunks"
    __table_args__ = (
        UniqueConstraint("document_id", "ordinal", name="uq_knowledge_chunk_position"),
        CheckConstraint("ordinal > 0 AND part > 0"),
        CheckConstraint(
            "(section_line IS NOT NULL AND section_line > 0 "
            "AND page_start IS NULL AND page_end IS NULL) OR "
            "(section_line IS NULL AND page_start IS NOT NULL AND page_end IS NOT NULL "
            "AND page_start > 0 AND page_end >= page_start)",
            name="ck_knowledge_chunk_location",
        ),
    )

    id: Mapped[int] = mapped_column(primary_key=True)
    document_id: Mapped[int] = mapped_column(ForeignKey("knowledge_documents.id"))
    ordinal: Mapped[int]  # 整份文档内的顺序
    part: Mapped[int]  # 同一章节内的顺序
    title: Mapped[str]
    body: Mapped[str]
    section_line: Mapped[int | None]
    page_start: Mapped[int | None]
    page_end: Mapped[int | None]
    source_urls: Mapped[list[str]] = mapped_column(JSON)
    embedding: Mapped[list[float]] = mapped_column(VECTOR(512))


# 发布记录与导入分开。一个发布版本固定一组文档 ID，新增文档不会改变已有问答的依据。
class KnowledgeRelease(KnowledgeBase):
    __tablename__ = "knowledge_releases"

    id: Mapped[int] = mapped_column(primary_key=True)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())


class ReleaseDocument(KnowledgeBase):
    __tablename__ = "knowledge_release_documents"

    release_id: Mapped[int] = mapped_column(ForeignKey("knowledge_releases.id"), primary_key=True)
    document_id: Mapped[int] = mapped_column(ForeignKey("knowledge_documents.id"), primary_key=True)
