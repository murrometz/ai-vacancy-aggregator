"""pin selected channels per search

Revision ID: 0006
Revises: 0005
"""
from alembic import op
import sqlalchemy as sa

revision = "0006"
down_revision = "0005"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.add_column("search_queries", sa.Column("ranked_channels", sa.Text(), nullable=True))
    op.add_column("search_queries", sa.Column("channels_ranked_at", sa.DateTime(timezone=True), nullable=True))


def downgrade() -> None:
    op.drop_column("search_queries", "channels_ranked_at")
    op.drop_column("search_queries", "ranked_channels")