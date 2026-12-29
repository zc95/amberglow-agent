"""enable pgvector

Revision ID: e4db6cfdcdfb
Revises: 75df3d971214
Create Date: 2026-12-29 10:15:04.813879

"""

from collections.abc import Sequence

from alembic import op

# revision identifiers, used by Alembic.
revision: str = "e4db6cfdcdfb"
down_revision: str = "75df3d971214"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


# 安装包提供扩展文件，当前 PostgreSQL 数据库还需单独启用。SQLite 跳过此步。
def upgrade() -> None:
    if op.get_bind().dialect.name == "postgresql":
        op.execute("CREATE EXTENSION IF NOT EXISTS vector")


# 扩展可能在本次迁移前就已启用，且其他表也可能依赖它，回退时保留扩展。
def downgrade() -> None:
    pass
