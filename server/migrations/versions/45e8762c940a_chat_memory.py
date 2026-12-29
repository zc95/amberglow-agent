"""匿名用户与对话检查点归属。"""

from alembic import op

revision = "45e8762c940a"
down_revision = "68aac7bf400a"


def upgrade():
    if op.get_bind().dialect.name != "postgresql":
        return
    op.execute("""
        CREATE TABLE shooting.chat_owners (
            owner text PRIMARY KEY,
            revision uuid NOT NULL,
            expires_at timestamptz NOT NULL
        )
    """)
    op.execute("CREATE INDEX owners_expiry ON shooting.chat_owners(expires_at)")
    op.execute("""
        CREATE TABLE shooting.chat_threads (
            thread_id text PRIMARY KEY,
            owner text NOT NULL REFERENCES shooting.chat_owners(owner),
            scene text NOT NULL,
            expires_at timestamptz NOT NULL
        )
    """)
    op.execute("CREATE INDEX threads_scene ON shooting.chat_threads(owner,scene)")
    op.execute("CREATE INDEX threads_expiry ON shooting.chat_threads(expires_at)")


def downgrade():
    if op.get_bind().dialect.name == "postgresql":
        op.drop_table("chat_threads", schema="shooting")
        op.drop_table("chat_owners", schema="shooting")
