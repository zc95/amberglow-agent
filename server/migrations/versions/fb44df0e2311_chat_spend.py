"""单独保留按日汇总的助手费用，不关联用户。"""

import sqlalchemy as sa
from alembic import op

revision = "fb44df0e2311"
down_revision = "be91fd07c742"


def upgrade():
    op.create_table(
        "chat_spend",
        sa.Column("day", sa.Date(), primary_key=True),
        sa.Column("nano", sa.BigInteger(), nullable=False),
    )


def downgrade():
    op.drop_table("chat_spend")
