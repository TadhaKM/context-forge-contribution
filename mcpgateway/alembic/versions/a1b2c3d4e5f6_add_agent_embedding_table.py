# -*- coding: utf-8 -*-
"""add agent_embeddings table for A2A semantic discovery

Revision ID: a1b2c3d4e5f6
Revises: 318935c50562, 3c3bf8d7e868, f2a3b4c5d6e7
Create Date: 2026-03-20

Adds the agent_embeddings table to support semantic discovery of A2A agents.
Stores description and capability embeddings per agent with HNSW indexes
for fast cosine-similarity search on PostgreSQL (pgvector).

Also merges heads: 318935c50562 (user_id metrics), 3c3bf8d7e868
(interaction_type/context_hash), and f2a3b4c5d6e7 (dynamic servers +
grant source) into a single head.
"""

from typing import Sequence, Union

import sqlalchemy as sa
from alembic import op

revision: str = "a1b2c3d4e5f6"
down_revision: Union[str, Sequence[str], None] = ("318935c50562", "3c3bf8d7e868", "f2a3b4c5d6e7")
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def _is_postgresql(bind) -> bool:
    return bind.dialect.name == "postgresql"


def upgrade() -> None:
    """Create agent_embeddings table with vector columns and HNSW indexes."""
    bind = op.get_bind()
    is_pg = _is_postgresql(bind)

    if is_pg:
        # Ensure pgvector extension exists
        op.execute("CREATE EXTENSION IF NOT EXISTS vector")

        op.create_table(
            "agent_embeddings",
            sa.Column("id", sa.String(36), primary_key=True, nullable=False),
            sa.Column("agent_id", sa.String(36), sa.ForeignKey("a2a_agents.id", ondelete="CASCADE"), nullable=False),
            sa.Column("agent_name", sa.String(255), nullable=False),
            sa.Column("description_embedding", sa.Column.element_type if False else sa.LargeBinary(), nullable=False),
            sa.Column("capability_embedding", sa.Column.element_type if False else sa.LargeBinary(), nullable=True),
            sa.Column("capabilities", sa.JSON(), nullable=True),
            sa.Column("skills", sa.JSON(), nullable=True),
            sa.Column("model_name", sa.String(255), nullable=False, server_default="text-embedding-3-small"),
            sa.Column("created_at", sa.DateTime(timezone=True), server_default=sa.func.now(), nullable=False),
            sa.Column("updated_at", sa.DateTime(timezone=True), server_default=sa.func.now(), nullable=False),
        )

        # Replace the placeholder binary columns with actual vector columns
        op.execute("ALTER TABLE agent_embeddings DROP COLUMN description_embedding")
        op.execute("ALTER TABLE agent_embeddings ADD COLUMN description_embedding vector(1536) NOT NULL")
        op.execute("ALTER TABLE agent_embeddings DROP COLUMN capability_embedding")
        op.execute("ALTER TABLE agent_embeddings ADD COLUMN capability_embedding vector(1536)")

        # HNSW indexes for cosine similarity search
        op.execute(
            "CREATE INDEX idx_agent_embeddings_desc_hnsw ON agent_embeddings "
            "USING hnsw (description_embedding vector_cosine_ops) "
            "WITH (m = 12, ef_construction = 64)"
        )
        op.execute(
            "CREATE INDEX idx_agent_embeddings_cap_hnsw ON agent_embeddings "
            "USING hnsw (capability_embedding vector_cosine_ops) "
            "WITH (m = 12, ef_construction = 64)"
        )
    else:
        # SQLite / other: use JSON for embedding storage
        op.create_table(
            "agent_embeddings",
            sa.Column("id", sa.String(36), primary_key=True, nullable=False),
            sa.Column("agent_id", sa.String(36), nullable=False),
            sa.Column("agent_name", sa.String(255), nullable=False),
            sa.Column("description_embedding", sa.JSON(), nullable=False),
            sa.Column("capability_embedding", sa.JSON(), nullable=True),
            sa.Column("capabilities", sa.JSON(), nullable=True),
            sa.Column("skills", sa.JSON(), nullable=True),
            sa.Column("model_name", sa.String(255), nullable=False, server_default="text-embedding-3-small"),
            sa.Column("created_at", sa.DateTime(timezone=True), server_default=sa.func.now(), nullable=False),
            sa.Column("updated_at", sa.DateTime(timezone=True), server_default=sa.func.now(), nullable=False),
        )

    # Standard indexes (both backends)
    op.create_index("idx_agent_embeddings_agent_id", "agent_embeddings", ["agent_id"])
    op.create_index("idx_agent_embeddings_agentid_model", "agent_embeddings", ["agent_id", "model_name"])
    op.create_index("idx_agent_embeddings_agentid_created", "agent_embeddings", ["agent_id", "created_at"])


def downgrade() -> None:
    """Drop agent_embeddings table and all associated indexes."""
    bind = op.get_bind()
    is_pg = _is_postgresql(bind)

    if is_pg:
        op.execute("DROP INDEX IF EXISTS idx_agent_embeddings_desc_hnsw")
        op.execute("DROP INDEX IF EXISTS idx_agent_embeddings_cap_hnsw")

    op.drop_index("idx_agent_embeddings_agentid_created", table_name="agent_embeddings")
    op.drop_index("idx_agent_embeddings_agentid_model", table_name="agent_embeddings")
    op.drop_index("idx_agent_embeddings_agent_id", table_name="agent_embeddings")
    op.drop_table("agent_embeddings")
