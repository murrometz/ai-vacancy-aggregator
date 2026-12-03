"""initial tables

Revision ID: 0001
Revises:
Create Date: 2025-01-01 00:00:00

"""
import sqlalchemy as sa

from alembic import op

revision = "0001"
down_revision = None
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.create_table(
        "users",
        sa.Column("id", sa.Integer(), primary_key=True),
        sa.Column("email", sa.Text(), nullable=False, unique=True),
        sa.Column("password_hash", sa.Text(), nullable=False),
        sa.Column("display_name", sa.Text()),
        sa.Column("created_at", sa.DateTime(timezone=True), server_default=sa.func.now()),
    )
    op.create_table(
        "resumes",
        sa.Column("id", sa.Integer(), primary_key=True),
        sa.Column("user_id", sa.Integer(), sa.ForeignKey("users.id", ondelete="CASCADE"), nullable=False),
        sa.Column("title", sa.Text(), nullable=False),
        sa.Column("content", sa.Text(), nullable=False),
        sa.Column("created_at", sa.DateTime(timezone=True), server_default=sa.func.now()),
    )
    op.create_table(
        "cover_letter_templates",
        sa.Column("id", sa.Integer(), primary_key=True),
        sa.Column("user_id", sa.Integer(), sa.ForeignKey("users.id", ondelete="CASCADE"), nullable=False),
        sa.Column("title", sa.Text(), nullable=False),
        sa.Column("template_text", sa.Text(), nullable=False),
        sa.Column("auto_adapt", sa.Boolean(), nullable=False, server_default=sa.false()),
        sa.Column("created_at", sa.DateTime(timezone=True), server_default=sa.func.now()),
    )
    op.create_table(
        "search_queries",
        sa.Column("id", sa.Integer(), primary_key=True),
        sa.Column("user_id", sa.Integer(), sa.ForeignKey("users.id", ondelete="CASCADE"), nullable=False),
        sa.Column("query_text", sa.Text(), nullable=False),
        sa.Column("telegram_channels", sa.Text(), server_default=""),
        sa.Column("work_format", sa.Text()),
        sa.Column("salary_min", sa.Integer()),
        sa.Column("salary_max", sa.Integer()),
        sa.Column("resume_id", sa.Integer(), sa.ForeignKey("resumes.id", ondelete="SET NULL")),
        sa.Column("cover_letter_id", sa.Integer(), sa.ForeignKey("cover_letter_templates.id", ondelete="SET NULL")),
        sa.Column("is_active", sa.Boolean(), nullable=False, server_default=sa.true()),
        sa.Column("created_at", sa.DateTime(timezone=True), server_default=sa.func.now()),
    )
    op.create_table(
        "vacancies",
        sa.Column("id", sa.Integer(), primary_key=True),
        sa.Column("user_id", sa.Integer(), sa.ForeignKey("users.id", ondelete="CASCADE"), nullable=False),
        sa.Column("title", sa.Text(), nullable=False),
        sa.Column("company_name", sa.Text()),
        sa.Column("company_url", sa.Text()),
        sa.Column("vacancy_url", sa.Text(), nullable=False),
        sa.Column("source", sa.Text(), nullable=False),
        sa.Column("source_id", sa.Text()),
        sa.Column("raw_text", sa.Text()),
        sa.Column("content_hash", sa.Text(), nullable=False),
        sa.Column("skills_match", sa.SmallInteger()),
        sa.Column("experience_match", sa.SmallInteger()),
        sa.Column("match_summary", sa.Text()),
        sa.Column("low_confidence", sa.Boolean(), nullable=False, server_default=sa.false()),
        sa.Column("work_format", sa.Text()),
        sa.Column("salary_min", sa.Integer()),
        sa.Column("salary_max", sa.Integer()),
        sa.Column("salary_currency", sa.Text()),
        sa.Column("location", sa.Text()),
        sa.Column("telegram", sa.Text()),
        sa.Column("email", sa.Text()),
        sa.Column("other_contacts", sa.Text()),
        sa.Column("status", sa.Text(), nullable=False, server_default="new"),
        sa.Column("application_sent", sa.Boolean(), nullable=False, server_default=sa.false()),
        sa.Column("resume_id", sa.Integer(), sa.ForeignKey("resumes.id", ondelete="SET NULL")),
        sa.Column("date_posted", sa.DateTime(timezone=True)),
        sa.Column("date_created", sa.DateTime(timezone=True), server_default=sa.func.now()),
        sa.UniqueConstraint("user_id", "source", "content_hash", name="uq_vacancy_dedup"),
    )
    op.create_index("idx_vacancies_user_score", "vacancies", ["user_id", "skills_match", "experience_match"])


def downgrade() -> None:
    op.drop_index("idx_vacancies_user_score", table_name="vacancies")
    op.drop_table("vacancies")
    op.drop_table("search_queries")
    op.drop_table("cover_letter_templates")
    op.drop_table("resumes")
    op.drop_table("users")
