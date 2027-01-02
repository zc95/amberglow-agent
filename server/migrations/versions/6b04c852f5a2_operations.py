"""隔离运行统计和短期对话归档。SQLite 不采集运营数据。"""

from alembic import op

revision = "6b04c852f5a2"
down_revision = "39cc3fa88341"


def upgrade():
    if op.get_bind().dialect.name != "postgresql":
        return
    op.execute("""
    CREATE SCHEMA ops;
    REVOKE ALL ON SCHEMA ops FROM PUBLIC;
    CREATE TABLE ops.events (
        id bigint GENERATED ALWAYS AS IDENTITY PRIMARY KEY,
        at timestamptz NOT NULL, kind text NOT NULL, name text NOT NULL,
        status text NOT NULL, city text NOT NULL, rid text NOT NULL,
        code smallint NOT NULL, ms int NOT NULL, amount numeric NOT NULL,
        meta jsonb NOT NULL, expires timestamptz NOT NULL
    );
    CREATE INDEX events_expiry ON ops.events(expires);
    CREATE INDEX events_kind_time ON ops.events(kind,at DESC);
    CREATE INDEX events_time ON ops.events(at DESC);
    CREATE INDEX events_request ON ops.events(rid) WHERE rid<>'';
    CREATE TABLE ops.daily (
        day date NOT NULL, kind text NOT NULL, name text NOT NULL,
        status text NOT NULL, city text NOT NULL,
        n bigint NOT NULL, ms bigint NOT NULL, amount numeric NOT NULL,
        calls bigint NOT NULL, input bigint NOT NULL, cached bigint NOT NULL, output bigint NOT NULL,
        incomplete bigint NOT NULL, first_ms bigint NOT NULL, first_n bigint NOT NULL,
        PRIMARY KEY(day,kind,name,status,city)
    );
    CREATE TABLE ops.visitors (day date, visitor text, PRIMARY KEY(day,visitor));
    CREATE TABLE ops.dialogues (
        rid text PRIMARY KEY, at timestamptz NOT NULL DEFAULT now(),
        owner text NOT NULL, scene text NOT NULL, question text NOT NULL, answer text
    );
    CREATE INDEX dialogues_scope ON ops.dialogues(owner,scene);
    CREATE INDEX dialogues_time ON ops.dialogues(at);
    CREATE TABLE ops.state (name text PRIMARY KEY, at timestamptz NOT NULL, value jsonb NOT NULL);
    CREATE VIEW ops.messages AS SELECT rid,question,answer FROM ops.dialogues
        WHERE at>now()-interval '30 days';
    CREATE VIEW ops.snapshots AS SELECT id,city,fetched_at,payload FROM public.forecast_snapshots;
    CREATE VIEW ops.spend AS SELECT day,nano FROM public.chat_spend;
    """)


def downgrade():
    if op.get_bind().dialect.name == "postgresql":
        op.execute("""
        DROP VIEW ops.spend,ops.snapshots,ops.messages;
        DROP TABLE ops.state,ops.dialogues,ops.visitors,ops.daily,ops.events;
        DROP SCHEMA ops;
        """)
