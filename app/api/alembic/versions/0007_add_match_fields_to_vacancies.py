"""add match fields to vacancies

Revision ID: 0007
Revises: 0006
Create Date: 2026-11-30
"""
from alembic import op
import sqlalchemy as sa
from sqlalchemy.dialects.postgresql import JSONB

revision = "0007"
down_revision = "0006"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.add_column("vacancies", sa.Column("average_match", sa.SmallInteger(), nullable=True))
    op.add_column("vacancies", sa.Column("query_conflict", sa.Boolean(), nullable=False, server_default=sa.text("false")))
    op.add_column("vacancies", sa.Column("conflict_reasons", JSONB(), nullable=True))
    op.add_column("vacancies", sa.Column("match_category", sa.Text(), nullable=False, server_default=sa.text("'pending'")))
    op.create_index("ix_vacancies_user_category", "vacancies", ["user_id", "match_category"])

    op.execute("""
        UPDATE vacancies SET match_category = CASE
            WHEN skills_match IS NULL THEN 'pending'
            WHEN skills_match = 0 AND experience_match = 0 THEN 'other'
            WHEN average_match IS NULL THEN
                CASE WHEN (skills_match + experience_match) / 2 >= 70 THEN 'match' ELSE 'weak' END
            WHEN average_match >= 70 THEN 'match'
            ELSE 'weak'
        END
    """)


def downgrade() -> None:
    op.drop_index("ix_vacancies_user_category", table_name="vacancies")
    op.drop_column("vacancies", "match_category")
    op.drop_column("vacancies", "conflict_reasons")
    op.drop_column("vacancies", "query_conflict")
    op.drop_column("vacancies", "average_match")
