"""拍摄计划归属、版本和幂等操作。LangGraph 在同一独立 schema 维护检查点。"""

from alembic import op

revision = "68aac7bf400a"
down_revision = "49710e2def93"


def upgrade() -> None:
    if op.get_bind().dialect.name != "postgresql":
        return
    op.execute("CREATE SCHEMA shooting")
    op.execute("""
        CREATE TABLE shooting.plans (
            id uuid PRIMARY KEY,
            owner text NOT NULL,
            version integer NOT NULL,
            view jsonb NOT NULL,
            expires_at timestamptz NOT NULL
        )
    """)
    op.execute("CREATE INDEX plans_expiry ON shooting.plans (expires_at)")
    op.execute("CREATE INDEX plans_owner ON shooting.plans (owner, expires_at DESC)")
    op.execute("""
        CREATE TABLE shooting.operations (
            owner text NOT NULL,
            operation_id uuid NOT NULL,
            plan_id uuid NOT NULL REFERENCES shooting.plans(id) ON DELETE CASCADE,
            fingerprint text NOT NULL,
            result jsonb NOT NULL,
            PRIMARY KEY (owner, operation_id)
        )
    """)
    op.execute("CREATE INDEX operations_plan ON shooting.operations (plan_id)")


def downgrade() -> None:
    if op.get_bind().dialect.name == "postgresql":
        op.execute("DROP SCHEMA shooting CASCADE")
