# -*- coding: utf-8 -*-
"""Unit tests for the Agent Semantic Search Service."""

# Standard
import json
from unittest.mock import AsyncMock, MagicMock, patch

# Third-Party
import pytest

# First-Party
from mcpgateway.schemas import AgentSearchResult
from mcpgateway.services.agent_semantic_search_service import (
    AgentSemanticSearchService,
    get_agent_semantic_search_service,
)


def _make_result(agent_name="agent-1", score=0.85):
    return AgentSearchResult(
        agent_name=agent_name,
        agent_id=f"id-{agent_name}",
        description=f"Description for {agent_name}",
        capabilities={"chat": True},
        agent_type="generic",
        endpoint_url="http://localhost:8080",
        similarity_score=score,
        match_type="description",
    )


class TestSearchAgents:
    """Tests for search_agents."""

    @pytest.mark.asyncio
    async def test_basic_search(self):
        service = AgentSemanticSearchService()
        service.embedding_service = MagicMock()
        service.embedding_service.embed_query = AsyncMock(return_value=[0.1] * 1536)
        service.vector_search_service = MagicMock()
        service.vector_search_service.search_similar_agents = AsyncMock(
            return_value=[_make_result()]
        )

        with patch.object(service, "_get_redis_cache", new_callable=AsyncMock, return_value=None), \
             patch.object(service, "_set_redis_cache", new_callable=AsyncMock):
            results = await service.search_agents(
                query="travel booking",
                db=MagicMock(),
            )

        assert len(results) == 1
        assert results[0].agent_name == "agent-1"

    @pytest.mark.asyncio
    async def test_empty_query_raises(self):
        service = AgentSemanticSearchService()
        with pytest.raises(ValueError, match="cannot be empty"):
            await service.search_agents(query="")

    @pytest.mark.asyncio
    async def test_invalid_limit_raises(self):
        service = AgentSemanticSearchService()
        with pytest.raises(ValueError, match="Limit must be"):
            await service.search_agents(query="test", limit=0)

    @pytest.mark.asyncio
    async def test_invalid_threshold_raises(self):
        service = AgentSemanticSearchService()
        with pytest.raises(ValueError, match="Threshold must be"):
            await service.search_agents(query="test", threshold=1.5)

    @pytest.mark.asyncio
    async def test_invalid_search_field_raises(self):
        service = AgentSemanticSearchService()
        with pytest.raises(ValueError, match="search_field"):
            await service.search_agents(query="test", search_field="invalid")

    @pytest.mark.asyncio
    async def test_redis_cache_hit(self):
        service = AgentSemanticSearchService()
        cached = [_make_result()]

        with patch.object(service, "_get_redis_cache", new_callable=AsyncMock, return_value=cached):
            results = await service.search_agents(query="cached query", db=MagicMock())

        assert results == cached

    @pytest.mark.asyncio
    async def test_memory_cache_hit(self):
        service = AgentSemanticSearchService()
        cached = [_make_result()]

        with patch.object(service, "_get_redis_cache", new_callable=AsyncMock, return_value=None):
            with patch.object(service, "_get_memory_cache", return_value=cached):
                results = await service.search_agents(query="cached query", db=MagicMock())

        assert results == cached

    @pytest.mark.asyncio
    async def test_search_with_no_db_uses_fresh_session(self):
        service = AgentSemanticSearchService()
        service.embedding_service = MagicMock()
        service.embedding_service.embed_query = AsyncMock(return_value=[0.1] * 1536)
        service.vector_search_service = MagicMock()
        service.vector_search_service.search_similar_agents = AsyncMock(return_value=[])

        with patch.object(service, "_get_redis_cache", new_callable=AsyncMock, return_value=None), \
             patch.object(service, "_set_redis_cache", new_callable=AsyncMock), \
             patch("mcpgateway.services.agent_semantic_search_service.fresh_db_session") as mock_ctx:
            mock_session = MagicMock()
            mock_ctx.return_value.__enter__ = MagicMock(return_value=mock_session)
            mock_ctx.return_value.__exit__ = MagicMock(return_value=False)

            results = await service.search_agents(query="test")

        assert results == []


class TestApplyFilters:
    """Tests for _apply_filters."""

    def test_no_filters(self):
        service = AgentSemanticSearchService()
        results = [_make_result()]
        assert service._apply_filters(results, None) == results
        assert service._apply_filters(results, {}) == results

    def test_filter_by_agent_type(self):
        service = AgentSemanticSearchService()
        results = [
            _make_result("agent-1"),
            AgentSearchResult(
                agent_name="agent-2", agent_id="id-agent-2",
                description="Agent 2", capabilities={}, agent_type="openai",
                endpoint_url="http://localhost", similarity_score=0.7,
                match_type="description",
            ),
        ]

        filtered = service._apply_filters(results, {"agent_type": "openai"})
        assert len(filtered) == 1
        assert filtered[0].agent_name == "agent-2"

    def test_empty_results(self):
        service = AgentSemanticSearchService()
        assert service._apply_filters([], {"agent_type": "generic"}) == []


class TestNormalizeQuery:
    def test_strips_and_lowercases(self):
        service = AgentSemanticSearchService()
        assert service._normalize_query("  Hello World  ") == "hello world"


class TestCacheKey:
    def test_includes_all_params(self):
        service = AgentSemanticSearchService()
        key = service._make_cache_key("test", 10, 0.5, "description")
        assert "test" in key
        assert "10" in key
        assert "0.5" in key
        assert "description" in key


class TestMemoryCache:
    def test_set_and_get(self):
        service = AgentSemanticSearchService()
        results = [_make_result()]
        service._set_memory_cache("key1", results)
        assert service._get_memory_cache("key1") == results

    def test_expired_returns_none(self):
        import time
        service = AgentSemanticSearchService()
        service._memory_cache["expired"] = (time.time() - 10, [_make_result()])
        assert service._get_memory_cache("expired") is None

    def test_miss_returns_none(self):
        service = AgentSemanticSearchService()
        assert service._get_memory_cache("nonexistent") is None


class TestRedisCache:
    """Tests for Redis cache get/set methods."""

    @pytest.mark.asyncio
    async def test_get_redis_cache_no_client(self):
        service = AgentSemanticSearchService()
        with patch("mcpgateway.services.agent_semantic_search_service.get_redis_client", new_callable=AsyncMock, return_value=None):
            result = await service._get_redis_cache("key")
        assert result is None

    @pytest.mark.asyncio
    async def test_get_redis_cache_miss(self):
        service = AgentSemanticSearchService()
        mock_client = AsyncMock()
        mock_client.get = AsyncMock(return_value=None)
        with patch("mcpgateway.services.agent_semantic_search_service.get_redis_client", new_callable=AsyncMock, return_value=mock_client):
            result = await service._get_redis_cache("key")
        assert result is None

    @pytest.mark.asyncio
    async def test_get_redis_cache_hit(self):
        service = AgentSemanticSearchService()
        cached_data = [_make_result().model_dump()]
        mock_client = AsyncMock()
        mock_client.get = AsyncMock(return_value=json.dumps(cached_data))
        with patch("mcpgateway.services.agent_semantic_search_service.get_redis_client", new_callable=AsyncMock, return_value=mock_client):
            result = await service._get_redis_cache("key")
        assert len(result) == 1
        assert result[0].agent_name == "agent-1"

    @pytest.mark.asyncio
    async def test_set_redis_cache_no_client(self):
        service = AgentSemanticSearchService()
        with patch("mcpgateway.services.agent_semantic_search_service.get_redis_client", new_callable=AsyncMock, return_value=None):
            await service._set_redis_cache("key", [_make_result()])
        # Should not raise

    @pytest.mark.asyncio
    async def test_set_redis_cache_success(self):
        service = AgentSemanticSearchService()
        mock_client = AsyncMock()
        mock_client.set = AsyncMock()
        with patch("mcpgateway.services.agent_semantic_search_service.get_redis_client", new_callable=AsyncMock, return_value=mock_client):
            await service._set_redis_cache("key", [_make_result()])
        mock_client.set.assert_called_once()


class TestFilterByTags:
    """Tests for _filter_by_tags."""

    def test_empty_tags_returns_all(self):
        service = AgentSemanticSearchService()
        results = [_make_result()]
        assert service._filter_by_tags(results, []) == results

    def test_empty_results_returns_empty(self):
        service = AgentSemanticSearchService()
        assert service._filter_by_tags([], ["tag1"]) == []

    def test_filter_by_string_tags(self):
        service = AgentSemanticSearchService()
        results = [_make_result("agent-1"), _make_result("agent-2")]

        mock_agent1 = MagicMock()
        mock_agent1.id = "id-agent-1"
        mock_agent1.tags = ["travel", "booking"]

        mock_agent2 = MagicMock()
        mock_agent2.id = "id-agent-2"
        mock_agent2.tags = ["weather"]

        mock_db = MagicMock()
        mock_db.query.return_value.filter.return_value.all.return_value = [mock_agent1, mock_agent2]

        with patch("mcpgateway.services.agent_semantic_search_service.fresh_db_session") as mock_ctx:
            mock_ctx.return_value.__enter__ = MagicMock(return_value=mock_db)
            mock_ctx.return_value.__exit__ = MagicMock(return_value=False)
            filtered = service._filter_by_tags(results, ["travel"])

        assert len(filtered) == 1
        assert filtered[0].agent_name == "agent-1"

    def test_filter_by_dict_tags(self):
        service = AgentSemanticSearchService()
        results = [_make_result("agent-1")]

        mock_agent = MagicMock()
        mock_agent.id = "id-agent-1"
        mock_agent.tags = [{"id": "travel", "label": "Travel"}, {"id": "booking", "label": "Booking"}]

        mock_db = MagicMock()
        mock_db.query.return_value.filter.return_value.all.return_value = [mock_agent]

        with patch("mcpgateway.services.agent_semantic_search_service.fresh_db_session") as mock_ctx:
            mock_ctx.return_value.__enter__ = MagicMock(return_value=mock_db)
            mock_ctx.return_value.__exit__ = MagicMock(return_value=False)
            filtered = service._filter_by_tags(results, ["travel"])

        assert len(filtered) == 1

    def test_filter_by_tags_db_error_returns_original(self):
        service = AgentSemanticSearchService()
        results = [_make_result()]

        with patch("mcpgateway.services.agent_semantic_search_service.fresh_db_session", side_effect=Exception("DB error")):
            filtered = service._filter_by_tags(results, ["tag1"])

        assert filtered == results

    def test_apply_filters_with_tags(self):
        """Test _apply_filters delegates to _filter_by_tags."""
        service = AgentSemanticSearchService()
        results = [_make_result()]

        with patch.object(service, "_filter_by_tags", return_value=results) as mock_filter:
            service._apply_filters(results, {"tags": ["travel"]})
            mock_filter.assert_called_once_with(results, ["travel"])


class TestSingleton:
    def test_returns_same_instance(self):
        with patch("mcpgateway.services.agent_semantic_search_service._agent_semantic_search_service", None):
            s1 = get_agent_semantic_search_service()
            s2 = get_agent_semantic_search_service()
            assert s1 is s2
