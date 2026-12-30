"""移除拍摄计划，保留同一 schema 的对话与偏好。"""

import sqlalchemy as sa
from alembic import op

revision = "be91fd07c742"
down_revision = "45e8762c940a"


def upgrade() -> None:
    bind = op.get_bind()
    if bind.dialect.name != "postgresql":
        return
    # 新库尚未启动应用时，LangGraph 的表还没有创建。
    inspector = sa.inspect(bind)
    for table in ("checkpoint_writes", "checkpoint_blobs", "checkpoints"):
        if inspector.has_table(table, schema="shooting"):
            op.execute(
                f"DELETE FROM shooting.{table} AS c USING shooting.plans AS p "
                "WHERE c.thread_id = p.id::text"
            )
    op.drop_table("operations", schema="shooting")
    op.drop_table("plans", schema="shooting")


def downgrade() -> None:
    # 回退仅恢复表结构，历史数据需要从备份恢复。
    if op.get_bind().dialect.name != "postgresql":
        return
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
