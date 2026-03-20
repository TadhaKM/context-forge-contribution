# -*- coding: utf-8 -*-
"""Location: ./mcpgateway/services/agent_semantic_search_service.py
Copyright 2025
SPDX-License-Identifier: Apache-2.0

Agent Semantic Search Service for A2A agent discovery.

Orchestrates semantic search by coordinating between:
- EmbeddingService (query embedding generation)
- AgentVectorSearchService (vector similarity search)

Mirrors the SemanticSearchService pattern used for tool discovery.
"""

# Standard
import json
import logging
import time
from typing import Any, Dict, List, Optional, Tuple

# Third-Party
from sqlalchemy.orm import Session

# First-Party
from mcpgateway.config import settings
from mcpgateway.db import A2AAgent, fresh_db_session
from mcpgateway.schemas import AgentSearchResult
from mcpgateway.services.agent_vector_search_service import AgentVectorSearchService
from mcpgateway.services.embedding_service import EmbeddingService
from mcpgateway.utils.redis_client import get_redis_client

logger = logging.getLogger(__name__)


class AgentSemanticSearchService:
    """Orchestrates semantic search over A2A agent embeddings.

    Coordinates embedding generation and vector search to provide
    semantic agent discovery capabilities. Supports caching via
    Redis (primary) and in-memory (fallback).
    """

    CACHE_TTL_SECONDS = 60

    def __init__(self):
        self.embedding_service = EmbeddingService()
        self.vector_search_service = AgentVectorSearchService()
        self._memory_cache: Dict[str, Tuple[float, List[AgentSearchResult]]] = {}

    # -- Helpers --

    def _normalize_query(self, query: str) -> str:
        return query.strip().lower()

    def _make_cache_key(self, query: str, limit: int, threshold: Optional[float], search_field: str) -> str:
        return f"agent_semantic:{query}:{limit}:{threshold}:{search_field}"

    # -- Memory cache --

    def _get_memory_cache(self, key: str) -> Optional[List[AgentSearchResult]]:
        entry = self._memory_cache.get(key)
        if not entry:
            return None
        expires_at, results = entry
        if time.time() > expires_at:
            del self._memory_cache[key]
            return None
        return results

    def _set_memory_cache(self, key: str, results: List[AgentSearchResult]) -> None:
        self._memory_cache[key] = (
            time.time() + self.CACHE_TTL_SECONDS,
            results,
        )

    # -- Redis cache --

    async def _get_redis_cache(self, key: str) -> Optional[List[AgentSearchResult]]:
        client = await get_redis_client()
        if not client:
            return None
        raw = await client.get(key)
        if not raw:
            return None
        data = json.loads(raw)
        return [AgentSearchResult(**item) for item in data]

    async def _set_redis_cache(self, key: str, results: List[AgentSearchResult]) -> None:
        client = await get_redis_client()
        if not client:
            return
        payload = json.dumps([r.model_dump() for r in results])
        await client.set(key, payload, ex=self.CACHE_TTL_SECONDS)

    # -- Public API --

    async def search_agents(
        self,
        query: str,
        db: Optional[Session] = None,
        limit: int = 10,
        threshold: Optional[float] = None,
        search_field: str = "description",
        filters: Optional[Dict[str, Any]] = None,
    ) -> List[AgentSearchResult]:
        """Perform semantic search for A2A agents matching the query.

        Args:
            query: Natural language search query.
            db: Database session for vector search.
            limit: Maximum number of results (1-50).
            threshold: Optional similarity threshold (0-1).
            search_field: "description", "capability", or "both".
            filters: Optional dict with keys: tags, agent_type.

        Returns:
            List of matching agents ranked by relevance.

        Raises:
            ValueError: If parameters are invalid.
            RuntimeError: If search operation fails.
        """
        if not query or not query.strip():
            raise ValueError("Query cannot be empty")

        if limit < 1 or limit > 50:
            raise ValueError("Limit must be between 1 and 50")

        if threshold is not None and (threshold < 0.0 or threshold > 1.0):
            raise ValueError("Threshold must be between 0.0 and 1.0")

        if search_field not in ("description", "capability", "both"):
            raise ValueError("search_field must be 'description', 'capability', or 'both'")

        normalized_query = self._normalize_query(query)
        cache_key = self._make_cache_key(normalized_query, limit, threshold, search_field)

        # 1. Try Redis
        cached = await self._get_redis_cache(cache_key)
        if cached is not None:
            return self._apply_filters(cached, filters)

        # 2. Try memory fallback
        cached = self._get_memory_cache(cache_key)
        if cached is not None:
            return self._apply_filters(cached, filters)

        # 3. Compute
        embedding = await self.embedding_service.embed_query(normalized_query)

        if db is None:
            with fresh_db_session() as session:
                results = await self.vector_search_service.search_similar_agents(
                    embedding=embedding,
                    limit=limit,
                    threshold=threshold,
                    db=session,
                    search_field=search_field,
                )
        else:
            results = await self.vector_search_service.search_similar_agents(
                embedding=embedding,
                limit=limit,
                threshold=threshold,
                db=db,
                search_field=search_field,
            )

        # 4. Cache (before filtering so cache is reusable with different filters)
        await self._set_redis_cache(cache_key, results)
        self._set_memory_cache(cache_key, results)

        # 5. Apply filters
        return self._apply_filters(results, filters)

    def _apply_filters(
        self,
        results: List[AgentSearchResult],
        filters: Optional[Dict[str, Any]],
    ) -> List[AgentSearchResult]:
        """Apply post-search filters to results.

        Args:
            results: Search results to filter.
            filters: Dict with optional keys: tags, agent_type.

        Returns:
            Filtered results.
        """
        if not filters or not results:
            return results

        filtered = results

        # Filter by tags: agent must have at least one matching tag
        filter_tags = filters.get("tags")
        if filter_tags:
            # Need to load actual tags from DB for filtering
            filtered = self._filter_by_tags(filtered, filter_tags)

        # Filter by agent_type
        filter_type = filters.get("agent_type")
        if filter_type:
            filtered = [r for r in filtered if r.agent_type == filter_type]

        return filtered

    def _filter_by_tags(
        self,
        results: List[AgentSearchResult],
        tags: List[str],
    ) -> List[AgentSearchResult]:
        """Filter results by agent tags (requires DB lookup)."""
        if not tags or not results:
            return results

        agent_ids = [r.agent_id for r in results]

        try:
            with fresh_db_session() as db:
                agents = db.query(A2AAgent).filter(A2AAgent.id.in_(agent_ids)).all()
                agents_with_tags = set()
                for agent in agents:
                    agent_tags = agent.tags or []
                    tag_strs = []
                    for t in agent_tags:
                        if isinstance(t, dict):
                            tag_strs.append(t.get("id") or t.get("label", ""))
                        else:
                            tag_strs.append(str(t))
                    if any(t in tags for t in tag_strs):
                        agents_with_tags.add(agent.id)

                return [r for r in results if r.agent_id in agents_with_tags]
        except Exception as e:
            logger.warning("Tag filtering failed: %s", e)
            return results


# Singleton
_agent_semantic_search_service: Optional[AgentSemanticSearchService] = None


def get_agent_semantic_search_service() -> AgentSemanticSearchService:
    """Get or create the singleton AgentSemanticSearchService instance."""
    global _agent_semantic_search_service  # pylint: disable=global-statement
    if _agent_semantic_search_service is None:
        _agent_semantic_search_service = AgentSemanticSearchService()
    return _agent_semantic_search_service
