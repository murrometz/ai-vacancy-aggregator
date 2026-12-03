"""vacancies.search_query_id: какой поиск нашёл вакансию

Revision ID: 0004
Revises: 0003
Create Date: 2026-01-01 00:00:00

"""
import sqlalchemy as sa

from alembic import op

revision = "0004"
down_revision = "0003"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.add_column("vacancies", sa.Column("search_query_id", sa.Integer(), nullable=True))
    op.create_foreign_key(
        "fk_vacancies_search_query_id",
        "vacancies",
        "search_queries",
        ["search_query_id"],
        ["id"],
        ondelete="SET NULL",
    )
    op.create_index("ix_vacancies_search_query_id", "vacancies", ["search_query_id"])


def downgrade() -> None:
    op.drop_index("ix_vacancies_search_query_id", table_name="vacancies")
    op.drop_constraint("fk_vacancies_search_query_id", "vacancies", type_="foreignkey")
    op.drop_column("vacancies", "search_query_id")
