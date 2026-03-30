"""add_conversation_discovery_tables

Revision ID: y1a2b3c4d5e6
Revises: x3y4z5a6b7c8
Create Date: 2026-03-30

Copyright 2025
SPDX-License-Identifier: Apache-2.0
Authors: Group 19
"""

# Standard
from typing import Sequence, Union

# Third-Party
from alembic import op
import sqlalchemy as sa


# revision identifiers, used by Alembic.
revision: str = "y1a2b3c4d5e6"
down_revision: Union[str, Sequence[str], None] = "x3y4z5a6b7c8"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    """Create discovery_conversation_sessions and discovery_conversation_turns tables."""
    bind = op.get_bind()
    dialect_name = bind.dialect.name

    if dialect_name == "postgresql":
        now_expr = sa.text("now()")
    else:
        now_expr = sa.text("(datetime('now'))")

    op.create_table(
        "discovery_conversation_sessions",
        sa.Column("session_id", sa.String(36), nullable=False),
        sa.Column("user_email", sa.String(255), nullable=False),
        sa.Column("created_at", sa.DateTime(timezone=True), server_default=now_expr, nullable=False),
        sa.Column("last_accessed", sa.DateTime(timezone=True), server_default=now_expr, nullable=False),
        sa.Column("expires_at", sa.DateTime(timezone=True), nullable=False),
        sa.PrimaryKeyConstraint("session_id", name="pk_discovery_conversation_sessions"),
    )
    op.create_index(
        "idx_discovery_sessions_user_email",
        "discovery_conversation_sessions",
        ["user_email"],
    )

    op.create_table(
        "discovery_conversation_turns",
        sa.Column("id", sa.Integer(), autoincrement=True, nullable=False),
        sa.Column("session_id", sa.String(36), nullable=False),
        sa.Column("role", sa.String(10), nullable=False),
        sa.Column("message", sa.Text(), nullable=False),
        sa.Column("resolved_tool_names", sa.Text(), nullable=True),
        sa.Column("created_at", sa.DateTime(timezone=True), server_default=now_expr, nullable=False),
        sa.PrimaryKeyConstraint("id", name="pk_discovery_conversation_turns"),
        sa.ForeignKeyConstraint(
            ["session_id"],
            ["discovery_conversation_sessions.session_id"],
            name="fk_discovery_turns_session_id",
            ondelete="CASCADE",
        ),
    )
    op.create_index(
        "idx_discovery_turns_session_id",
        "discovery_conversation_turns",
        ["session_id"],
    )


def downgrade() -> None:
    """Drop discovery_conversation_sessions and discovery_conversation_turns tables."""
    bind = op.get_bind()
    inspector = sa.inspect(bind)
    existing_tables = inspector.get_table_names()

    if "discovery_conversation_turns" in existing_tables:
        existing_indexes = {idx["name"] for idx in inspector.get_indexes("discovery_conversation_turns")}
        if "idx_discovery_turns_session_id" in existing_indexes:
            op.drop_index("idx_discovery_turns_session_id", table_name="discovery_conversation_turns")
        op.drop_table("discovery_conversation_turns")

    if "discovery_conversation_sessions" in existing_tables:
        existing_indexes = {idx["name"] for idx in inspector.get_indexes("discovery_conversation_sessions")}
        if "idx_discovery_sessions_user_email" in existing_indexes:
            op.drop_index("idx_discovery_sessions_user_email", table_name="discovery_conversation_sessions")
        op.drop_table("discovery_conversation_sessions")
