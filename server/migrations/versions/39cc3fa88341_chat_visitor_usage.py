"""按北京时间自然日累计匿名访客提问次数。"""

import sqlalchemy as sa
from alembic import op

revision = "39cc3fa88341"
down_revision = "fb44df0e2311"


def upgrade():
    op.create_table(
        "chat_visitor_usage",
        sa.Column("day", sa.Date(), primary_key=True),
        sa.Column("visitor", sa.String(64), primary_key=True),
        sa.Column("questions", sa.Integer(), nullable=False),
        if_not_exists=True,
    )


def downgrade():
    op.drop_table("chat_visitor_usage")
