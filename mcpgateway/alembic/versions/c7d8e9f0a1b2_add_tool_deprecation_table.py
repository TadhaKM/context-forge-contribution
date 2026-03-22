# -*- coding: utf-8 -*-
"""Add tool_deprecations table.

Revision ID: c7d8e9f0a1b2
Revises: a1b2c3d4e5f6
Create Date: 2026-03-22

"""

# Standard
from typing import Sequence, Union

# Third-Party
import sqlalchemy as sa
from alembic import op

# revision identifiers, used by Alembic.
revision: str = "c7d8e9f0a1b2"
down_revision: Union[str, Sequence[str], None] = "a1b2c3d4e5f6"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    """Create tool_deprecations table if it does not already exist."""
    inspector = sa.inspect(op.get_bind())

    # Skip if table already exists (idempotent)
    if "tool_deprecations" in inspector.get_table_names():
        return

    op.create_table(
        "tool_deprecations",
        sa.Column("id", sa.String(36), primary_key=True),
        sa.Column(
            "tool_id",
            sa.String(36),
            sa.ForeignKey("tools.id", ondelete="CASCADE"),
            nullable=False,
            unique=True,
        ),
        sa.Column("deprecated_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("sunset_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("removal_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("reason", sa.Text, nullable=False),
        sa.Column("deprecated_by", sa.String(255), nullable=True),
        sa.Column("replacements", sa.JSON, nullable=True),
        sa.Column("parameter_mapping", sa.JSON, nullable=True),
        sa.Column("migration_guide", sa.Text, nullable=True),
        sa.Column("breaking_changes", sa.JSON, nullable=True),
        sa.Column("enforcement", sa.String(10), nullable=False, server_default="warn"),
    )
    op.create_index("ix_tool_deprecations_tool_id", "tool_deprecations", ["tool_id"])


def downgrade() -> None:
    """Drop tool_deprecations table."""
    inspector = sa.inspect(op.get_bind())
    if "tool_deprecations" not in inspector.get_table_names():
        return
    op.drop_index("ix_tool_deprecations_tool_id", table_name="tool_deprecations")
    op.drop_table("tool_deprecations")
