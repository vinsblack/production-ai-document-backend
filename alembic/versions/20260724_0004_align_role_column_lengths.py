"""Align security role column lengths with the ORM metadata.

Revision ID: 20260724_0004
Revises: 20260724_0003
"""

from collections.abc import Sequence

import sqlalchemy as sa

from alembic import op

revision: str = "20260724_0004"
down_revision: str | None = "20260724_0003"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    for table_name in ("users", "api_keys"):
        with op.batch_alter_table(table_name) as batch_op:
            batch_op.alter_column(
                "role",
                existing_type=sa.String(length=8),
                type_=sa.String(length=20),
                existing_nullable=False,
            )


def downgrade() -> None:
    for table_name in ("users", "api_keys"):
        with op.batch_alter_table(table_name) as batch_op:
            batch_op.alter_column(
                "role",
                existing_type=sa.String(length=20),
                type_=sa.String(length=8),
                existing_nullable=False,
            )
