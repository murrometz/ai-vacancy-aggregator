"""dedup by (user_id, source, source_id)

Revision ID: 0003
Revises: 0002
Create Date: 2026-01-01 00:00:00

"""
import sqlalchemy as sa

from alembic import op

revision = "0003"
down_revision = "0002"
branch_labels = None
depends_on = None


def upgrade() -> None:
    # сносим дубли: на каждый (user_id, source, source_id) оставляем самую свежую запись
    op.execute(
        """
        DELETE FROM vacancies v
        USING vacancies w
        WHERE v.id < w.id
          AND v.user_id = w.user_id
          AND v.source = w.source
          AND v.source_id IS NOT NULL
          AND v.source_id = w.source_id
        """
    )
    # уникальный дедуп по источнику; частичный индекс, т.к. source_id nullable:
    # в PostgreSQL уникальность не распространяется на NULL
    op.create_index(
        "uq_vacancy_source_id",
        "vacancies",
        ["user_id", "source", "source_id"],
        unique=True,
        postgresql_where=sa.text("source_id IS NOT NULL"),
    )


def downgrade() -> None:
    op.drop_index("uq_vacancy_source_id", table_name="vacancies")
