"""event_log — бизнес-события наблюдаемости

Revision ID: 0010
Revises: 0009
Create Date: 2026-12-01
"""
from alembic import op

revision = "0010"
down_revision = "0009"
branch_labels = None
depends_on = None


def upgrade() -> None:
    # одна команда — один op.execute: asyncpg не умеет несколько
    # команд в одном prepared statement
    op.execute("""
        CREATE TABLE event_log (
            id          BIGSERIAL PRIMARY KEY,
            created_at  TIMESTAMPTZ NOT NULL DEFAULT now(),
            trace_id    VARCHAR(64),
            user_id     UUID,
            event_type  VARCHAR(64) NOT NULL,
            severity    VARCHAR(8) NOT NULL DEFAULT 'info',
            payload     JSONB NOT NULL DEFAULT '{}'
        )
    """)
    op.execute("CREATE INDEX idx_event_log_type_created ON event_log (event_type, created_at)")
    op.execute("CREATE INDEX idx_event_log_user_created ON event_log (user_id, created_at)")


def downgrade() -> None:
    op.execute("DROP TABLE IF EXISTS event_log")
