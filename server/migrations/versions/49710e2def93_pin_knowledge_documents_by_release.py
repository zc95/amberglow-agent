"""pin knowledge documents by release

Revision ID: 49710e2def93
Revises: dc0d67736fbd
Create Date: 2026-12-29 13:07:21.092424

"""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

# revision identifiers, used by Alembic.
revision: str = "49710e2def93"
down_revision: str | Sequence[str] | None = "dc0d67736fbd"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    """Upgrade schema."""
    if op.get_bind().dialect.name != "postgresql":
        return
    op.create_table(
        "knowledge_releases",
        sa.Column("id", sa.Integer(), nullable=False),
        sa.Column(
            "created_at",
            sa.DateTime(timezone=True),
            server_default=sa.text("now()"),
            nullable=False,
        ),
        sa.PrimaryKeyConstraint("id"),
    )
    op.create_table(
        "knowledge_release_documents",
        sa.Column("release_id", sa.Integer(), nullable=False),
        sa.Column("document_id", sa.Integer(), nullable=False),
        sa.ForeignKeyConstraint(
            ["document_id"],
            ["knowledge_documents.id"],
        ),
        sa.ForeignKeyConstraint(
            ["release_id"],
            ["knowledge_releases.id"],
        ),
        sa.PrimaryKeyConstraint("release_id", "document_id"),
    )


def downgrade() -> None:
    """Downgrade schema."""
    if op.get_bind().dialect.name != "postgresql":
        return
    op.drop_table("knowledge_release_documents")
    op.drop_table("knowledge_releases")
