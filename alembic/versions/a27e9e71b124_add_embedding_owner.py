"""Add nullable owner without assigning existing documents.

Revision ID: a27e9e71b124
Revises: 99d6bc53b244
"""

from alembic import op
import sqlalchemy as sa

revision = "a27e9e71b124"
down_revision = "99d6bc53b244"
branch_labels = None
depends_on = None


def upgrade() -> None:
    """Keep legacy rows unowned and index the authorization predicate."""
    op.add_column(
        "embeddings", sa.Column("user_id", sa.String(), nullable=True)
    )
    op.create_index("ix_embeddings_user_id", "embeddings", ["user_id"])


def downgrade() -> None:
    """Remove ownership only when no owned data exists."""
    connection = op.get_bind()
    if connection.execute(
        sa.text("SELECT 1 FROM embeddings WHERE user_id IS NOT NULL LIMIT 1")
    ).first():
        raise RuntimeError("Cannot remove ownership while owned rows exist")
    op.drop_index("ix_embeddings_user_id", table_name="embeddings")
    op.drop_column("embeddings", "user_id")
