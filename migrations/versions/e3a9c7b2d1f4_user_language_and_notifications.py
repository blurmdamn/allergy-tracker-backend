"""user bot language and notifications switch

Revision ID: e3a9c7b2d1f4
Revises: c5e8a2d4f6b1
Create Date: 2026-11-29 16:00:00

"""

from typing import Sequence, Union

from alembic import op
import sqlalchemy as sa


revision: str = "e3a9c7b2d1f4"
down_revision: Union[str, Sequence[str], None] = "c5e8a2d4f6b1"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    op.add_column(
        "users",
        sa.Column("language", sa.String(length=8), nullable=False, server_default="ru"),
    )
    op.add_column(
        "users",
        sa.Column("notifications_enabled", sa.Boolean(), nullable=False, server_default=sa.true()),
    )


def downgrade() -> None:
    op.drop_column("users", "notifications_enabled")
    op.drop_column("users", "language")
