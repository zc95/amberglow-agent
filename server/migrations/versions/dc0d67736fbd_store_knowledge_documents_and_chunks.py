"""store knowledge documents and chunks

Revision ID: dc0d67736fbd
Revises: e4db6cfdcdfb
Create Date: 2026-12-29 10:23:32.276800

"""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op
from pgvector.sqlalchemy import VECTOR

# revision identifiers, used by Alembic.
revision: str = "dc0d67736fbd"
down_revision: str | Sequence[str] | None = "e4db6cfdcdfb"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


# 先建文档版本，再用外键把每个文本块关联到对应版本。
def upgrade() -> None:
    """Upgrade schema."""
    if op.get_bind().dialect.name != "postgresql":
        return
    op.create_table(
        "knowledge_documents",
        sa.Column("id", sa.Integer(), nullable=False),
        sa.Column("source", sa.String(), nullable=False),
        sa.Column("content_hash", sa.String(length=64), nullable=False),
        sa.Column("parser_version", sa.String(), nullable=False),
        sa.Column("model_name", sa.String(), nullable=False),
        sa.Column("model_revision", sa.String(), nullable=False),
        sa.Column("chunk_count", sa.Integer(), nullable=False),
        sa.Column(
            "created_at",
            sa.DateTime(timezone=True),
            server_default=sa.text("now()"),
            nullable=False,
        ),
        sa.CheckConstraint("chunk_count > 0"),
        sa.PrimaryKeyConstraint("id"),
        sa.UniqueConstraint(
            "source",
            "content_hash",
            "parser_version",
            "model_name",
            "model_revision",
            name="uq_knowledge_document_version",
        ),
    )
    op.create_table(
        "knowledge_chunks",
        sa.Column("id", sa.Integer(), nullable=False),
        sa.Column("document_id", sa.Integer(), nullable=False),
        sa.Column("ordinal", sa.Integer(), nullable=False),
        sa.Column("part", sa.Integer(), nullable=False),
        sa.Column("title", sa.String(), nullable=False),
        sa.Column("body", sa.String(), nullable=False),
        sa.Column("section_line", sa.Integer(), nullable=True),
        sa.Column("page_start", sa.Integer(), nullable=True),
        sa.Column("page_end", sa.Integer(), nullable=True),
        sa.Column("source_urls", sa.JSON(), nullable=False),
        sa.Column("embedding", VECTOR(512), nullable=False),
        sa.CheckConstraint(
            "(section_line IS NOT NULL AND section_line > 0 AND page_start IS NULL AND page_end IS NULL) OR (section_line IS NULL AND page_start IS NOT NULL AND page_end IS NOT NULL AND page_start > 0 AND page_end >= page_start)",
            name="ck_knowledge_chunk_location",
        ),
        sa.CheckConstraint("ordinal > 0 AND part > 0"),
        sa.ForeignKeyConstraint(
            ["document_id"],
            ["knowledge_documents.id"],
        ),
        sa.PrimaryKeyConstraint("id"),
        sa.UniqueConstraint("document_id", "ordinal", name="uq_knowledge_chunk_position"),
    )


# 回退时先删除引用文档的文本块表，避免外键冲突。
def downgrade() -> None:
    """Downgrade schema."""
    if op.get_bind().dialect.name != "postgresql":
        return
    op.drop_table("knowledge_chunks")
    op.drop_table("knowledge_documents")
