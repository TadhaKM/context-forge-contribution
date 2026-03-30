# -*- coding: utf-8 -*-
"""add tool_ranking_scores and search_events tables

Revision ID: x3y4z5a6b7c8
Revises: w2x3y4z5a6b7
Create Date: 2026-03-29

Creates the tool_ranking_scores table (pre-computed composite ranking scores per tool)
and the search_events table (audit log for A/B ranking method tracking).
"""

from typing import Sequence, Union

import sqlalchemy as sa
from alembic import op

# revision identifiers, used by Alembic.
revision: str = "x3y4z5a6b7c8"
down_revision: Union[str, Sequence[str], None] = "w2x3y4z5a6b7"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    inspector = sa.inspect(op.get_bind())
    existing_tables = inspector.get_table_names()

    if "tool_ranking_scores" not in existing_tables:
        op.create_table(
            "tool_ranking_scores",
            sa.Column("id", sa.Integer(), nullable=False),
            sa.Column("tool_id", sa.String(36), nullable=False),
            sa.Column("composite_score", sa.Float(), nullable=False, server_default="0.0"),
            sa.Column("popularity_score", sa.Float(), nullable=False, server_default="0.0"),
            sa.Column("success_rate_score", sa.Float(), nullable=False, server_default="0.0"),
            sa.Column("latency_score", sa.Float(), nullable=False, server_default="0.0"),
            sa.Column("recency_score", sa.Float(), nullable=False, server_default="0.0"),
            sa.Column("trend_score", sa.Float(), nullable=False, server_default="0.0"),
            sa.Column("rating_score", sa.Float(), nullable=False, server_default="0.5"),
            sa.Column("popularity_weight", sa.Float(), nullable=False, server_default="0.25"),
            sa.Column("success_rate_weight", sa.Float(), nullable=False, server_default="0.20"),
            sa.Column("latency_weight", sa.Float(), nullable=False, server_default="0.15"),
            sa.Column("recency_weight", sa.Float(), nullable=False, server_default="0.15"),
            sa.Column("trend_weight", sa.Float(), nullable=False, server_default="0.15"),
            sa.Column("rating_weight", sa.Float(), nullable=False, server_default="0.10"),
            sa.Column("category", sa.String(255), nullable=True),
            sa.Column("computed_at", sa.DateTime(timezone=True), nullable=True),
            sa.ForeignKeyConstraint(["tool_id"], ["tools.id"], ondelete="CASCADE"),
            sa.PrimaryKeyConstraint("id"),
            sa.UniqueConstraint("tool_id", name="uq_tool_ranking_scores_tool_id"),
        )
        op.create_index("ix_tool_ranking_scores_tool_id", "tool_ranking_scores", ["tool_id"])
        op.create_index("ix_tool_ranking_scores_composite", "tool_ranking_scores", ["composite_score"])
        op.create_index("ix_tool_ranking_scores_category", "tool_ranking_scores", ["category"])

    if "search_events" not in existing_tables:
        op.create_table(
            "search_events",
            sa.Column("id", sa.Integer(), nullable=False),
            sa.Column("query", sa.Text(), nullable=False),
            sa.Column("user_email", sa.String(255), nullable=True),
            sa.Column("ranking_method", sa.String(20), nullable=False, server_default="baseline"),
            sa.Column("result_count", sa.Integer(), nullable=False, server_default="0"),
            sa.Column("timestamp", sa.DateTime(timezone=True), nullable=True),
            sa.PrimaryKeyConstraint("id"),
        )
        op.create_index("ix_search_events_timestamp", "search_events", ["timestamp"])
        op.create_index("ix_search_events_ranking_method", "search_events", ["ranking_method"])


def downgrade() -> None:
    inspector = sa.inspect(op.get_bind())
    existing_tables = inspector.get_table_names()

    if "search_events" in existing_tables:
        op.drop_index("ix_search_events_ranking_method", table_name="search_events")
        op.drop_index("ix_search_events_timestamp", table_name="search_events")
        op.drop_table("search_events")

    if "tool_ranking_scores" in existing_tables:
        op.drop_index("ix_tool_ranking_scores_category", table_name="tool_ranking_scores")
        op.drop_index("ix_tool_ranking_scores_composite", table_name="tool_ranking_scores")
        op.drop_index("ix_tool_ranking_scores_tool_id", table_name="tool_ranking_scores")
        op.drop_table("tool_ranking_scores")
