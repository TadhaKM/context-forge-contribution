# -*- coding: utf-8 -*-
"""add input_size_bytes, output_size_bytes, and error_type to tool_usage_events

Revision ID: w2x3y4z5a6b7
Revises: a1b2c3d4e5f6
Create Date: 2026-03-25

Adds payload size tracking (input_size_bytes, output_size_bytes) and structured
error classification (error_type) to the tool_usage_events table for issue #79.
"""

from typing import Sequence, Union

import sqlalchemy as sa
from alembic import op

# revision identifiers, used by Alembic.
revision: str = "w2x3y4z5a6b7"
down_revision: Union[str, Sequence[str], None] = "c7d8e9f0a1b2"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    inspector = sa.inspect(op.get_bind())

    if "tool_usage_events" not in inspector.get_table_names():
        # Fresh database: table is created directly from db.py models which
        # already include these columns, so no migration step needed.
        return

    existing_columns = [col["name"] for col in inspector.get_columns("tool_usage_events")]

    if "input_size_bytes" not in existing_columns:
        op.add_column(
            "tool_usage_events",
            sa.Column("input_size_bytes", sa.Integer(), nullable=True),
        )

    if "output_size_bytes" not in existing_columns:
        op.add_column(
            "tool_usage_events",
            sa.Column("output_size_bytes", sa.Integer(), nullable=True),
        )

    if "error_type" not in existing_columns:
        op.add_column(
            "tool_usage_events",
            sa.Column("error_type", sa.String(32), nullable=True),
        )


def downgrade() -> None:
    inspector = sa.inspect(op.get_bind())

    if "tool_usage_events" not in inspector.get_table_names():
        return

    existing_columns = [col["name"] for col in inspector.get_columns("tool_usage_events")]

    if "error_type" in existing_columns:
        op.drop_column("tool_usage_events", "error_type")

    if "output_size_bytes" in existing_columns:
        op.drop_column("tool_usage_events", "output_size_bytes")

    if "input_size_bytes" in existing_columns:
        op.drop_column("tool_usage_events", "input_size_bytes")
