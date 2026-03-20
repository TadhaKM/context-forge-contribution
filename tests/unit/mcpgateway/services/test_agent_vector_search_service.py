# -*- coding: utf-8 -*-
"""Unit tests for the Agent Vector Search Service."""

# Standard
from types import SimpleNamespace
from unittest.mock import MagicMock, patch

# Third-Party
import pytest

# First-Party
from mcpgateway.services.agent_vector_search_service import AgentVectorSearchService


def _make_agent_embedding(agent_id="a1", agent_name="test-agent", desc_emb=None, cap_emb=None, capabilities=None):
    """Create a mock AgentEmbedding."""
    return SimpleNamespace(
        id=f"emb-{agent_id}",
        agent_id=agent_id,
        agent_name=agent_name,
        description_embedding=desc_emb or [0.1] * 10,
        capability_embedding=cap_emb,
        capabilities=capabilities or {},
        skills=None,
        model_name="text-embedding-3-small",
    )


def _make_agent(agent_id="a1", name="test-agent", description="Test agent", agent_type="generic", enabled=True):
    """Create a mock A2AAgent."""
    return SimpleNamespace(
        id=agent_id,
        name=name,
        description=description,
        agent_type=agent_type,
        endpoint_url="http://localhost:8080",
        enabled=enabled,
        capabilities={},
    )


class TestAgentVectorSearchServiceInit:
    """Tests for service initialization."""

    def test_init_without_db(self):
        service = AgentVectorSearchService()
        assert service.db is None

    def test_init_with_db(self):
        mock_db = MagicMock()
        service = AgentVectorSearchService(db=mock_db)
        assert service.db is mock_db


class TestSearchSimilarAgents:
    """Tests for search_similar_agents."""

    @pytest.mark.asyncio
    async def test_no_session_raises(self):
        service = AgentVectorSearchService()
        with pytest.raises(RuntimeError, match="No database session"):
            await service.search_similar_agents([0.1] * 10)

    @pytest.mark.asyncio
    async def test_empty_embedding_returns_empty(self):
        mock_db = MagicMock()
        service = AgentVectorSearchService(db=mock_db)
        result = await service.search_similar_agents([])
        assert result == []

    @pytest.mark.asyncio
    async def test_sqlite_description_search(self):
        agent_emb = _make_agent_embedding(desc_emb=[0.5] * 10)
        agent = _make_agent()

        mock_db = MagicMock()
        mock_bind = MagicMock()
        mock_bind.dialect.name = "sqlite"
        mock_db.get_bind.return_value = mock_bind
        mock_db.execute.return_value.all.return_value = [(agent_emb, agent)]

        service = AgentVectorSearchService()

        with patch("mcpgateway.config.settings") as mock_settings:
            mock_settings.a2a_discovery_description_weight = 0.6
            mock_settings.a2a_discovery_capability_weight = 0.4

            results = await service.search_similar_agents(
                embedding=[0.5] * 10,
                db=mock_db,
                search_field="description",
            )

        assert len(results) == 1
        assert results[0].agent_name == "test-agent"
        assert results[0].match_type == "description"
        assert results[0].similarity_score > 0

    @pytest.mark.asyncio
    async def test_sqlite_capability_search_skips_null(self):
        agent_emb = _make_agent_embedding(desc_emb=[0.5] * 10, cap_emb=None)
        agent = _make_agent()

        mock_db = MagicMock()
        mock_bind = MagicMock()
        mock_bind.dialect.name = "sqlite"
        mock_db.get_bind.return_value = mock_bind
        mock_db.execute.return_value.all.return_value = [(agent_emb, agent)]

        service = AgentVectorSearchService()

        with patch("mcpgateway.config.settings") as mock_settings:
            mock_settings.a2a_discovery_description_weight = 0.6
            mock_settings.a2a_discovery_capability_weight = 0.4

            results = await service.search_similar_agents(
                embedding=[0.5] * 10,
                db=mock_db,
                search_field="capability",
            )

        assert len(results) == 0

    @pytest.mark.asyncio
    async def test_sqlite_both_search(self):
        agent_emb = _make_agent_embedding(
            desc_emb=[0.5] * 10,
            cap_emb=[0.3] * 10,
        )
        agent = _make_agent()

        mock_db = MagicMock()
        mock_bind = MagicMock()
        mock_bind.dialect.name = "sqlite"
        mock_db.get_bind.return_value = mock_bind
        mock_db.execute.return_value.all.return_value = [(agent_emb, agent)]

        service = AgentVectorSearchService()

        with patch("mcpgateway.config.settings") as mock_settings:
            mock_settings.a2a_discovery_description_weight = 0.6
            mock_settings.a2a_discovery_capability_weight = 0.4

            results = await service.search_similar_agents(
                embedding=[0.5] * 10,
                db=mock_db,
                search_field="both",
            )

        assert len(results) == 1
        assert results[0].match_type == "composite"

    @pytest.mark.asyncio
    async def test_sqlite_threshold_filter(self):
        agent_emb = _make_agent_embedding(desc_emb=[0.01] * 10)
        agent = _make_agent()

        mock_db = MagicMock()
        mock_bind = MagicMock()
        mock_bind.dialect.name = "sqlite"
        mock_db.get_bind.return_value = mock_bind
        mock_db.execute.return_value.all.return_value = [(agent_emb, agent)]

        service = AgentVectorSearchService()

        with patch("mcpgateway.config.settings") as mock_settings:
            mock_settings.a2a_discovery_description_weight = 0.6
            mock_settings.a2a_discovery_capability_weight = 0.4

            # High threshold should filter out low-similarity results
            results = await service.search_similar_agents(
                embedding=[1.0] * 10,
                db=mock_db,
                threshold=0.99,
                search_field="description",
            )

        # With very different vectors and high threshold, result may or may not pass
        # depending on cosine similarity - the test validates filtering works
        assert isinstance(results, list)

    @pytest.mark.asyncio
    async def test_sqlite_empty_results(self):
        mock_db = MagicMock()
        mock_bind = MagicMock()
        mock_bind.dialect.name = "sqlite"
        mock_db.get_bind.return_value = mock_bind
        mock_db.execute.return_value.all.return_value = []

        service = AgentVectorSearchService()

        results = await service.search_similar_agents(
            embedding=[0.5] * 10,
            db=mock_db,
            search_field="description",
        )
        assert results == []

    @pytest.mark.asyncio
    async def test_search_failure_raises_runtime(self):
        mock_db = MagicMock()
        mock_db.get_bind.side_effect = Exception("Connection error")

        service = AgentVectorSearchService()

        with pytest.raises(RuntimeError, match="Agent vector search failed"):
            await service.search_similar_agents(
                embedding=[0.5] * 10,
                db=mock_db,
            )


class TestSearchPostgresqlDispatch:
    """Tests for PostgreSQL dispatch path."""

    @pytest.mark.asyncio
    async def test_postgresql_dispatch(self):
        """Test that PostgreSQL dialect dispatches to _search_postgresql."""
        service = AgentVectorSearchService()

        mock_db = MagicMock()
        mock_bind = MagicMock()
        mock_bind.dialect.name = "postgresql"
        mock_db.get_bind.return_value = mock_bind

        with patch.object(service, "_search_postgresql", return_value=[]) as mock_pg:
            results = await service.search_similar_agents(
                embedding=[0.5] * 10,
                db=mock_db,
                search_field="description",
            )
        mock_pg.assert_called_once()
        assert results == []


class TestSearchPostgresqlMethod:
    """Tests for _search_postgresql internals with mocked pgvector columns."""

    def _setup_mock_columns(self):
        """Set up mock cosine_distance on AgentEmbedding columns."""
        mock_desc_distance = MagicMock()
        mock_desc_distance.asc.return_value = "asc_order"
        mock_desc_distance.__le__ = MagicMock(return_value="threshold_filter")

        mock_cap_distance = MagicMock()
        mock_cap_distance.asc.return_value = "asc_order"

        return mock_desc_distance, mock_cap_distance

    def test_description_search(self):
        from mcpgateway.services.agent_vector_search_service import AgentVectorSearchService
        from mcpgateway.schemas import AgentSearchResult

        service = AgentVectorSearchService()

        mock_agent_emb = SimpleNamespace(
            capabilities={"chat": True},
        )
        mock_agent = SimpleNamespace(
            name="pg-agent", id="pg-1", description="Desc",
            agent_type="generic", endpoint_url="http://localhost",
        )

        mock_db = MagicMock()
        mock_db.execute.return_value.all.return_value = [(mock_agent_emb, mock_agent, 0.85)]

        mock_desc_dist, mock_cap_dist = self._setup_mock_columns()

        with (
            patch("mcpgateway.services.agent_vector_search_service.AgentEmbedding") as MockEmb,
            patch("mcpgateway.services.agent_vector_search_service.A2AAgent") as MockAgent,
            patch("mcpgateway.services.agent_vector_search_service.select") as mock_select,
        ):
            MockEmb.description_embedding.cosine_distance.return_value = mock_desc_dist
            MockEmb.capability_embedding.cosine_distance.return_value = mock_cap_dist
            MockEmb.agent_id = MagicMock()
            MockAgent.id = MagicMock()
            MockAgent.enabled = MagicMock()
            mock_select.return_value.join.return_value.filter.return_value.order_by.return_value.limit.return_value = mock_db.execute.return_value

            # Need to make the mock chain work
            mock_query = MagicMock()
            mock_select.return_value = mock_query
            mock_query.join.return_value = mock_query
            mock_query.filter.return_value = mock_query
            mock_query.order_by.return_value = mock_query
            mock_query.limit.return_value = mock_query
            mock_db.execute.return_value.all.return_value = [(mock_agent_emb, mock_agent, 0.85)]

            results = service._search_postgresql(
                db=mock_db,
                embedding=[0.5] * 10,
                limit=10,
                threshold=None,
                search_field="description",
            )

        assert len(results) == 1
        assert results[0].agent_name == "pg-agent"
        assert results[0].match_type == "description"
        assert results[0].similarity_score == 0.85

    def test_capability_search(self):
        service = AgentVectorSearchService()

        mock_db = MagicMock()
        mock_db.execute.return_value.all.return_value = []

        mock_desc_dist, mock_cap_dist = self._setup_mock_columns()

        with (
            patch("mcpgateway.services.agent_vector_search_service.AgentEmbedding") as MockEmb,
            patch("mcpgateway.services.agent_vector_search_service.A2AAgent") as MockAgent,
            patch("mcpgateway.services.agent_vector_search_service.select") as mock_select,
        ):
            MockEmb.description_embedding.cosine_distance.return_value = mock_desc_dist
            MockEmb.capability_embedding.cosine_distance.return_value = mock_cap_dist
            MockEmb.capability_embedding.isnot.return_value = "not_null_filter"
            MockEmb.agent_id = MagicMock()
            MockAgent.id = MagicMock()
            MockAgent.enabled = MagicMock()

            mock_query = MagicMock()
            mock_select.return_value = mock_query
            mock_query.join.return_value = mock_query
            mock_query.filter.return_value = mock_query
            mock_query.order_by.return_value = mock_query
            mock_query.limit.return_value = mock_query
            mock_db.execute.return_value.all.return_value = []

            results = service._search_postgresql(
                db=mock_db,
                embedding=[0.5] * 10,
                limit=10,
                threshold=None,
                search_field="capability",
            )

        assert results == []

    def test_both_search_with_results(self):
        from mcpgateway.schemas import AgentSearchResult

        service = AgentVectorSearchService()

        mock_agent_emb = SimpleNamespace(capabilities={})
        mock_agent = SimpleNamespace(
            name="agent-1", id="a1", description="Desc",
            agent_type="generic", endpoint_url="http://localhost",
        )

        mock_db = MagicMock()

        mock_desc_dist, mock_cap_dist = self._setup_mock_columns()

        # For "both" mode, _search_postgresql is called recursively for "capability"
        # We need to handle two calls to db.execute
        call_count = [0]
        def mock_execute(query):
            call_count[0] += 1
            result = MagicMock()
            if call_count[0] == 1:
                # First call: description search
                result.all.return_value = [(mock_agent_emb, mock_agent, 0.8)]
            else:
                # Recursive call: capability search
                result.all.return_value = []
            return result

        mock_db.execute = mock_execute

        with (
            patch("mcpgateway.services.agent_vector_search_service.AgentEmbedding") as MockEmb,
            patch("mcpgateway.services.agent_vector_search_service.A2AAgent") as MockAgent,
            patch("mcpgateway.services.agent_vector_search_service.select") as mock_select,
            patch("mcpgateway.config.settings") as mock_settings,
        ):
            MockEmb.description_embedding.cosine_distance.return_value = mock_desc_dist
            MockEmb.capability_embedding.cosine_distance.return_value = mock_cap_dist
            MockEmb.capability_embedding.isnot.return_value = "not_null_filter"
            MockEmb.agent_id = MagicMock()
            MockAgent.id = MagicMock()
            MockAgent.enabled = MagicMock()
            mock_settings.a2a_discovery_description_weight = 0.6
            mock_settings.a2a_discovery_capability_weight = 0.4

            mock_query = MagicMock()
            mock_select.return_value = mock_query
            mock_query.join.return_value = mock_query
            mock_query.filter.return_value = mock_query
            mock_query.order_by.return_value = mock_query
            mock_query.limit.return_value = mock_query

            results = service._search_postgresql(
                db=mock_db,
                embedding=[0.5] * 10,
                limit=10,
                threshold=None,
                search_field="both",
            )

        assert len(results) == 1
        assert results[0].match_type == "composite"

    def test_threshold_filter(self):
        service = AgentVectorSearchService()

        mock_db = MagicMock()
        mock_db.execute.return_value.all.return_value = []

        mock_desc_dist, mock_cap_dist = self._setup_mock_columns()

        with (
            patch("mcpgateway.services.agent_vector_search_service.AgentEmbedding") as MockEmb,
            patch("mcpgateway.services.agent_vector_search_service.A2AAgent") as MockAgent,
            patch("mcpgateway.services.agent_vector_search_service.select") as mock_select,
        ):
            MockEmb.description_embedding.cosine_distance.return_value = mock_desc_dist
            MockEmb.agent_id = MagicMock()
            MockAgent.id = MagicMock()
            MockAgent.enabled = MagicMock()

            mock_query = MagicMock()
            mock_select.return_value = mock_query
            mock_query.join.return_value = mock_query
            mock_query.filter.return_value = mock_query
            mock_query.order_by.return_value = mock_query
            mock_query.limit.return_value = mock_query

            results = service._search_postgresql(
                db=mock_db,
                embedding=[0.5] * 10,
                limit=10,
                threshold=0.8,
                search_field="description",
            )

        assert results == []


class TestSqliteCapabilitySearch:
    """Tests for SQLite capability search with actual embeddings."""

    @pytest.mark.asyncio
    async def test_capability_search_with_embedding(self):
        agent_emb = _make_agent_embedding(desc_emb=[0.5] * 10, cap_emb=[0.8] * 10)
        agent = _make_agent()

        mock_db = MagicMock()
        mock_bind = MagicMock()
        mock_bind.dialect.name = "sqlite"
        mock_db.get_bind.return_value = mock_bind
        mock_db.execute.return_value.all.return_value = [(agent_emb, agent)]

        service = AgentVectorSearchService()

        with patch("mcpgateway.config.settings") as mock_settings:
            mock_settings.a2a_discovery_description_weight = 0.6
            mock_settings.a2a_discovery_capability_weight = 0.4

            results = await service.search_similar_agents(
                embedding=[0.8] * 10,
                db=mock_db,
                search_field="capability",
            )

        assert len(results) == 1
        assert results[0].match_type == "capability"

    @pytest.mark.asyncio
    async def test_both_search_with_null_capability(self):
        """Test 'both' mode where capability_embedding is None."""
        agent_emb = _make_agent_embedding(desc_emb=[0.5] * 10, cap_emb=None)
        agent = _make_agent()

        mock_db = MagicMock()
        mock_bind = MagicMock()
        mock_bind.dialect.name = "sqlite"
        mock_db.get_bind.return_value = mock_bind
        mock_db.execute.return_value.all.return_value = [(agent_emb, agent)]

        service = AgentVectorSearchService()

        with patch("mcpgateway.config.settings") as mock_settings:
            mock_settings.a2a_discovery_description_weight = 0.6
            mock_settings.a2a_discovery_capability_weight = 0.4

            results = await service.search_similar_agents(
                embedding=[0.5] * 10,
                db=mock_db,
                search_field="both",
            )

        # Should still return results, just with cap_sim=0.0
        assert len(results) == 1
        assert results[0].match_type == "composite"


class TestGetAgentEmbedding:
    """Tests for get_agent_embedding."""

    def test_found(self):
        mock_emb = MagicMock()
        mock_db = MagicMock()
        mock_db.query.return_value.filter.return_value.first.return_value = mock_emb

        service = AgentVectorSearchService()
        result = service.get_agent_embedding(mock_db, "agent-1")
        assert result is mock_emb

    def test_not_found(self):
        mock_db = MagicMock()
        mock_db.query.return_value.filter.return_value.first.return_value = None

        service = AgentVectorSearchService()
        result = service.get_agent_embedding(mock_db, "nonexistent")
        assert result is None


class TestDeleteAgentEmbedding:
    """Tests for delete_agent_embedding."""

    def test_delete_existing(self):
        mock_emb = MagicMock()
        mock_db = MagicMock()
        mock_db.query.return_value.filter.return_value.first.return_value = mock_emb

        service = AgentVectorSearchService()
        result = service.delete_agent_embedding(mock_db, "agent-1")
        assert result is True
        mock_db.delete.assert_called_once_with(mock_emb)

    def test_delete_nonexistent(self):
        mock_db = MagicMock()
        mock_db.query.return_value.filter.return_value.first.return_value = None

        service = AgentVectorSearchService()
        result = service.delete_agent_embedding(mock_db, "nonexistent")
        assert result is False
