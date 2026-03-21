# -*- coding: utf-8 -*-
"""Location: ./mcpgateway/services/agent_vector_search_service.py
Copyright 2025
SPDX-License-Identifier: Apache-2.0

Agent Vector Search Service for semantic similarity search over agent embeddings.

Primary backend (PostgreSQL):
    Uses pgvector's native cosine distance operator (<=>) for similarity search.
    Leverages HNSW indexes on the agent_embeddings table.

Fallback backend (SQLite):
    Loads embeddings into memory and computes cosine similarity using numpy.
"""

# Standard
import logging
from typing import List, Optional

# Third-Party
from sqlalchemy import select
from sqlalchemy.orm import Session

# First-Party
from mcpgateway.db import A2AAgent, AgentEmbedding
from mcpgateway.schemas import AgentSearchResult

logger = logging.getLogger(__name__)


class AgentVectorSearchService:
    """Service for vector similarity search over A2A agent embeddings.

    Uses pgvector for PostgreSQL (production) with HNSW-indexed cosine distance.
    Falls back to numpy-based cosine similarity on SQLite (dev/test).
    """

    def __init__(self, db: Optional[Session] = None):
        self.db = db

    async def search_similar_agents(
        self,
        embedding: List[float],
        limit: int = 10,
        threshold: Optional[float] = None,
        db: Optional[Session] = None,
        search_field: str = "description",
    ) -> List[AgentSearchResult]:
        """Search for agents similar to the given embedding vector.

        Args:
            embedding: Query embedding vector.
            limit: Maximum number of results (1-50).
            threshold: Optional similarity threshold (0-1).
            db: Optional database session.
            search_field: Which embedding to search: "description", "capability", or "both".

        Returns:
            List of AgentSearchResult objects ranked by similarity (highest first).
        """
        session = db or self.db
        if session is None:
            raise RuntimeError("No database session available for vector search")

        if not embedding:
            logger.warning("Empty embedding provided for agent similarity search")
            return []

        try:
            dialect_name = session.get_bind().dialect.name
            if dialect_name == "postgresql":
                return self._search_postgresql(session, embedding, limit, threshold, search_field)
            else:
                return self._search_sqlite(session, embedding, limit, threshold, search_field)
        except Exception as e:
            logger.error("Agent vector search failed: %s", e)
            raise RuntimeError(f"Agent vector search failed: {e}") from e

    def _search_postgresql(
        self,
        db: Session,
        embedding: List[float],
        limit: int,
        threshold: Optional[float],
        search_field: str,
    ) -> List[AgentSearchResult]:
        """Similarity search using pgvector's native cosine distance operator."""
        if search_field == "capability":
            distance_expr = AgentEmbedding.capability_embedding.cosine_distance(embedding)
            match_type = "capability"
        elif search_field == "both":
            # Search both and take the minimum distance (maximum similarity)
            desc_distance = AgentEmbedding.description_embedding.cosine_distance(embedding)
            cap_distance = AgentEmbedding.capability_embedding.cosine_distance(embedding)
            # Use description as primary, we'll re-rank in Python
            distance_expr = desc_distance
            match_type = "composite"
        else:
            distance_expr = AgentEmbedding.description_embedding.cosine_distance(embedding)
            match_type = "description"

        query = (
            select(
                AgentEmbedding,
                A2AAgent,
                (1 - distance_expr).label("similarity"),
            )
            .join(A2AAgent, AgentEmbedding.agent_id == A2AAgent.id)
            .filter(A2AAgent.enabled.is_(True))
        )

        if search_field == "capability":
            query = query.filter(AgentEmbedding.capability_embedding.isnot(None))

        if threshold is not None:
            query = query.filter(distance_expr <= (1 - threshold))

        query = query.order_by(distance_expr.asc()).limit(limit)
        rows = db.execute(query).all()

        results = [
            AgentSearchResult(
                agent_name=agent.name,
                agent_id=agent.id,
                description=agent.description,
                capabilities=agent_emb.capabilities,
                agent_type=agent.agent_type,
                endpoint_url=agent.endpoint_url,
                similarity_score=max(0.0, min(1.0, float(similarity))),
                match_type=match_type,
            )
            for agent_emb, agent, similarity in rows
        ]

        # For "both" mode, re-score with capability similarity if available
        if search_field == "both" and results:
            cap_results = self._search_postgresql(db, embedding, limit * 2, threshold, "capability")
            cap_scores = {r.agent_id: r.similarity_score for r in cap_results}
            from mcpgateway.config import settings  # pylint: disable=import-outside-toplevel

            desc_weight = settings.a2a_discovery_description_weight
            cap_weight = settings.a2a_discovery_capability_weight

            for r in results:
                cap_score = cap_scores.get(r.agent_id, 0.0)
                r.similarity_score = (r.similarity_score * desc_weight) + (cap_score * cap_weight)
                r.match_type = "composite"

            results.sort(key=lambda r: r.similarity_score, reverse=True)
            results = results[:limit]

        return results

    def _search_sqlite(
        self,
        db: Session,
        embedding: List[float],
        limit: int,
        threshold: Optional[float],
        search_field: str,
    ) -> List[AgentSearchResult]:
        """Fallback similarity search for SQLite (dev/test only)."""
        from mcpgateway.services.vector_search_service import _cosine_similarity_numpy  # pylint: disable=import-outside-toplevel

        query = (
            select(AgentEmbedding, A2AAgent)
            .join(A2AAgent, AgentEmbedding.agent_id == A2AAgent.id)
            .filter(A2AAgent.enabled.is_(True))
        )
        rows = db.execute(query).all()

        if not rows:
            return []

        from mcpgateway.config import settings  # pylint: disable=import-outside-toplevel

        desc_weight = settings.a2a_discovery_description_weight
        cap_weight = settings.a2a_discovery_capability_weight

        scored: List[tuple[float, AgentEmbedding, A2AAgent, str]] = []
        for agent_emb, agent in rows:
            if search_field == "description":
                similarity = _cosine_similarity_numpy(embedding, agent_emb.description_embedding)
                match_type = "description"
            elif search_field == "capability":
                if agent_emb.capability_embedding is None:
                    continue
                similarity = _cosine_similarity_numpy(embedding, agent_emb.capability_embedding)
                match_type = "capability"
            else:  # "both"
                desc_sim = _cosine_similarity_numpy(embedding, agent_emb.description_embedding)
                cap_sim = 0.0
                if agent_emb.capability_embedding:
                    cap_sim = _cosine_similarity_numpy(embedding, agent_emb.capability_embedding)
                similarity = (desc_sim * desc_weight) + (cap_sim * cap_weight)
                match_type = "composite"

            if threshold is not None and similarity < threshold:
                continue
            scored.append((similarity, agent_emb, agent, match_type))

        scored.sort(key=lambda x: x[0], reverse=True)
        scored = scored[:limit]

        return [
            AgentSearchResult(
                agent_name=agent.name,
                agent_id=agent.id,
                description=agent.description,
                capabilities=agent_emb.capabilities,
                agent_type=agent.agent_type,
                endpoint_url=agent.endpoint_url,
                similarity_score=similarity,
                match_type=match_type,
            )
            for similarity, agent_emb, agent, match_type in scored
        ]

    def get_agent_embedding(
        self,
        db: Session,
        agent_id: str,
    ) -> Optional[AgentEmbedding]:
        """Retrieve stored embedding for an agent.

        Args:
            db: Database session.
            agent_id: ID of the agent.

        Returns:
            AgentEmbedding if found, None otherwise.
        """
        return db.query(AgentEmbedding).filter(AgentEmbedding.agent_id == agent_id).first()

    def delete_agent_embedding(
        self,
        db: Session,
        agent_id: str,
    ) -> bool:
        """Delete stored embedding for an agent.

        Args:
            db: Database session.
            agent_id: ID of the agent.

        Returns:
            True if deleted, False if not found.
        """
        emb = self.get_agent_embedding(db, agent_id)
        if emb:
            db.delete(emb)
            db.commit()
            logger.info("Deleted embedding for agent %s", agent_id)
            return True
        logger.warning("No embedding found for agent %s", agent_id)
        return False
