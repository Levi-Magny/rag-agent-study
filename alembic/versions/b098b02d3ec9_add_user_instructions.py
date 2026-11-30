"""add user instructions

Revision ID: b098b02d3ec9
Revises: b462a41d9c31
Create Date: 2026-11-30 00:44:06.964213

"""
from typing import Sequence, Union

from alembic import op
import sqlalchemy as sa


# revision identifiers, used by Alembic.
revision: str = 'b098b02d3ec9'
down_revision: Union[str, Sequence[str], None] = 'b462a41d9c31'
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    """Create the user-owned instruction table."""
    op.create_table(
        "user_instructions",
        sa.Column("user_id", sa.String(), primary_key=True),
        sa.Column("content", sa.Text(), nullable=False),
    )


def downgrade() -> None:
    """Refuse to discard saved instructions during downgrade."""
    if op.get_bind().execute(
        sa.text("SELECT 1 FROM user_instructions LIMIT 1")
    ).first():
        raise RuntimeError("Cannot remove saved user instructions")
    op.drop_table("user_instructions")
