# app/api/alembic/versions/0009_per_user_scoring_quota.py
"""per-user daily scoring quota

Счётчик скорингов переезжает из памяти процесса в БД:
- лимит 200 считается на пользователя, а не на воркер;
- перезапуск воркера больше не сбрасывает квоту;
- при нескольких воркерах счёт остаётся честным.

Revision ID: 0009
Revises: 0008
Create Date: 2026-11-30
"""
from alembic import op
import sqlalchemy as sa
from sqlalchemy.dialects.postgresql import UUID

revision = "0009"
down_revision = "0008"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.create_table(
        "scoring_quota_usage",
        # день хранится в UTC — как в текущей квоте (date в timezone.utc)
        sa.Column("user_id", UUID(as_uuid=True),
                  sa.ForeignKey("users.id", ondelete="CASCADE"), nullable=False),
        sa.Column("day", sa.Date(), nullable=False),
        sa.Column("scored", sa.Integer(), nullable=False, server_default="0"),
        sa.PrimaryKeyConstraint("user_id", "day"),
    )


def downgrade() -> None:
    op.drop_table("scoring_quota_usage")
