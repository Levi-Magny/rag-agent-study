"""Distinguish issuer-bound owners from older subject-only owners.

Revision ID: b462a41d9c31
Revises: a27e9e71b124
"""

from alembic import op
import sqlalchemy as sa

revision = "b462a41d9c31"
down_revision = "a27e9e71b124"
branch_labels = None
depends_on = None


def upgrade() -> None:
    """Add an empty marker without attributing existing rows."""
    op.add_column(
        "embeddings", sa.Column("owner_format", sa.String(), nullable=True)
    )


def downgrade() -> None:
    """Refuse a downgrade that would reinterpret issuer-bound ownership."""
    if op.get_bind().execute(
        sa.text(
            "SELECT 1 FROM embeddings WHERE owner_format IS NOT NULL LIMIT 1"
        )
    ).first():
        raise RuntimeError("Cannot remove owner format while marked rows exist")
    op.drop_column("embeddings", "owner_format")
