"""删除停用的访客每日计数表，保留全站费用账本。"""

import sqlalchemy as sa
from alembic import op

revision = "da71f804b613"
down_revision = "6b04c852f5a2"


def upgrade():
    op.drop_table("chat_visitor_usage")


def downgrade():
    op.create_table(
        "chat_visitor_usage",
        sa.Column("day", sa.Date(), primary_key=True),
        sa.Column("visitor", sa.String(64), primary_key=True),
        sa.Column("questions", sa.Integer(), nullable=False),
    )
