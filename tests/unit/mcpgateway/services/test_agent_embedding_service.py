# -*- coding: utf-8 -*-
"""Unit tests for the Agent Embedding Service."""

# Standard
from types import SimpleNamespace
from unittest.mock import AsyncMock, MagicMock, Mock, patch

# Third-Party
import pytest

# First-Party
from mcpgateway.services.agent_embedding_service import (
    AgentEmbeddingService,
    index_agent_fire_and_forget,
    reindex_all_agents,
)


class TestPrepareAgentText:
    """Tests for prepare_agent_text."""

    def test_basic_agent(self):
        service = AgentEmbeddingService()
        result = service.prepare_agent_text({
            "name": "travel-agent",
            "description": "Books flights and hotels",
        })
        assert "travel-agent" in result
        assert "Books flights and hotels" in result

    def test_with_capabilities(self):
        service = AgentEmbeddingService()
        result = service.prepare_agent_text({
            "name": "search-agent",
            "capabilities": {"chat": True, "tools": ["search", "browse"]},
        })
        assert "search-agent" in result
        assert "capabilities:" in result
        assert "chat" in result

    def test_with_tags(self):
        service = AgentEmbeddingService()
        result = service.prepare_agent_text({
            "name": "test-agent",
            "tags": ["production", "stable"],
        })
        assert "tags: production, stable" in result

    def test_with_dict_tags(self):
        service = AgentEmbeddingService()
        result = service.prepare_agent_text({
            "name": "test-agent",
            "tags": [{"id": "prod", "label": "Production"}],
        })
        assert "tags: prod" in result

    def test_with_skills(self):
        service = AgentEmbeddingService()
        result = service.prepare_agent_text({
            "name": "test-agent",
            "skills": ["search", "summarize", "translate"],
        })
        assert "skills: search, summarize, translate" in result

    def test_with_agent_type(self):
        service = AgentEmbeddingService()
        result = service.prepare_agent_text({
            "name": "test-agent",
            "agent_type": "openai",
        })
        assert "type: openai" in result

    def test_empty_data(self):
        service = AgentEmbeddingService()
        result = service.prepare_agent_text({})
        assert result == ""

    def test_full_agent(self):
        service = AgentEmbeddingService()
        result = service.prepare_agent_text({
            "name": "full-agent",
            "description": "A complete agent",
            "capabilities": {"chat": True},
            "skills": ["research"],
            "tags": ["v1"],
            "agent_type": "custom",
        })
        assert "full-agent" in result
        assert "A complete agent" in result
        assert "capabilities:" in result
        assert "skills: research" in result
        assert "tags: v1" in result
        assert "type: custom" in result


class TestPrepareCapabilityText:
    """Tests for prepare_capability_text."""

    def test_boolean_capabilities(self):
        service = AgentEmbeddingService()
        result = service.prepare_capability_text({"chat": True, "tools": False})
        assert "chat" in result
        assert "tools" not in result

    def test_list_capabilities(self):
        service = AgentEmbeddingService()
        result = service.prepare_capability_text({"tools": ["search", "browse"]})
        assert "tools: search, browse" in result

    def test_dict_capabilities(self):
        service = AgentEmbeddingService()
        result = service.prepare_capability_text({"config": {"timeout": 30, "retries": 3}})
        assert "config:" in result

    def test_empty_capabilities(self):
        service = AgentEmbeddingService()
        assert service.prepare_capability_text({}) == ""
        assert service.prepare_capability_text(None) == ""

    def test_string_capability(self):
        service = AgentEmbeddingService()
        result = service.prepare_capability_text({"version": "2.0"})
        assert "version: 2.0" in result


class TestPrepareSkillsText:
    """Tests for prepare_skills_text."""

    def test_string_skills(self):
        service = AgentEmbeddingService()
        result = service.prepare_skills_text(["search", "summarize"])
        assert result == "search, summarize"

    def test_dict_skills(self):
        service = AgentEmbeddingService()
        result = service.prepare_skills_text([{"name": "search"}, {"id": "translate"}])
        assert "search" in result
        assert "translate" in result

    def test_empty_skills(self):
        service = AgentEmbeddingService()
        assert service.prepare_skills_text([]) == ""
        assert service.prepare_skills_text(None) == ""


class TestEmbedAgent:
    """Tests for embed_agent."""

    @pytest.mark.asyncio
    async def test_valid_agent(self):
        service = AgentEmbeddingService()
        mock_embed_service = MagicMock()
        mock_embed_service.embed_text = AsyncMock(return_value=[0.1] * 1536)
        service._embedding_service = mock_embed_service

        result = await service.embed_agent({"name": "test-agent", "description": "Test"})
        assert len(result) == 1536
        mock_embed_service.embed_text.assert_called_once()

    @pytest.mark.asyncio
    async def test_invalid_data_type(self):
        service = AgentEmbeddingService()
        with pytest.raises(ValueError, match="must be a dictionary"):
            await service.embed_agent("not-a-dict")

    @pytest.mark.asyncio
    async def test_missing_name(self):
        service = AgentEmbeddingService()
        with pytest.raises(ValueError, match="must include 'name'"):
            await service.embed_agent({"description": "No name"})

    @pytest.mark.asyncio
    async def test_embedding_failure_raises_runtime_error(self):
        service = AgentEmbeddingService()
        mock_embed_service = MagicMock()
        mock_embed_service.embed_text = AsyncMock(side_effect=Exception("API error"))
        service._embedding_service = mock_embed_service

        with pytest.raises(RuntimeError, match="Agent embedding failed"):
            await service.embed_agent({"name": "test-agent"})


class TestEmbedAgentFromDb:
    """Tests for embed_agent_from_db."""

    @pytest.mark.asyncio
    async def test_from_db_agent(self):
        service = AgentEmbeddingService()
        mock_embed_service = MagicMock()
        mock_embed_service.embed_text = AsyncMock(return_value=[0.5] * 1536)
        service._embedding_service = mock_embed_service

        agent = SimpleNamespace(
            name="db-agent",
            description="A database agent",
            capabilities={"chat": True, "skills": ["query"]},
            config={"skills": ["index"]},
            tags=["database"],
            agent_type="generic",
        )

        result = await service.embed_agent_from_db(agent)
        assert len(result) == 1536

    @pytest.mark.asyncio
    async def test_from_db_agent_no_description(self):
        service = AgentEmbeddingService()
        mock_embed_service = MagicMock()
        mock_embed_service.embed_text = AsyncMock(return_value=[0.1] * 1536)
        service._embedding_service = mock_embed_service

        agent = SimpleNamespace(
            name="minimal-agent",
            description=None,
            capabilities=None,
            config=None,
            tags=None,
            agent_type=None,
        )

        result = await service.embed_agent_from_db(agent)
        assert len(result) == 1536


class TestEmbedAgentComposite:
    """Tests for embed_agent_composite."""

    @pytest.mark.asyncio
    async def test_generates_both_embeddings(self):
        service = AgentEmbeddingService()
        mock_embed_service = MagicMock()
        mock_embed_service.embed_text = AsyncMock(return_value=[0.1] * 1536)
        mock_embed_service._model_name = "text-embedding-3-small"
        service._embedding_service = mock_embed_service

        agent = SimpleNamespace(
            name="composite-agent",
            description="A test agent",
            capabilities={"chat": True, "tools": ["search"]},
            config=None,
            tags=["test"],
            agent_type="generic",
        )

        with patch("mcpgateway.services.agent_embedding_service.settings") as mock_settings:
            mock_settings.a2a_discovery_description_weight = 0.6
            mock_settings.a2a_discovery_capability_weight = 0.4
            mock_settings.a2a_discovery_embed_capabilities = True

            result = await service.embed_agent_composite(agent)

        assert "description_embedding" in result
        assert "capability_embedding" in result
        assert result["agent_name"] == "composite-agent"
        assert len(result["description_embedding"]) == 1536

    @pytest.mark.asyncio
    async def test_no_capability_embedding_when_disabled(self):
        service = AgentEmbeddingService()
        mock_embed_service = MagicMock()
        mock_embed_service.embed_text = AsyncMock(return_value=[0.1] * 1536)
        service._embedding_service = mock_embed_service

        agent = SimpleNamespace(
            name="no-cap-agent",
            description="Agent without cap embedding",
            capabilities={"chat": True},
            config=None,
            tags=None,
            agent_type="generic",
        )

        with patch("mcpgateway.services.agent_embedding_service.settings") as mock_settings:
            mock_settings.a2a_discovery_description_weight = 0.6
            mock_settings.a2a_discovery_capability_weight = 0.4
            mock_settings.a2a_discovery_embed_capabilities = False

            result = await service.embed_agent_composite(agent)

        assert result["description_embedding"] is not None
        assert result["capability_embedding"] is None


class TestStoreAgentEmbedding:
    """Tests for store_agent_embedding."""

    def test_store_new_embedding(self):
        service = AgentEmbeddingService()
        db = MagicMock()
        db.query.return_value.filter.return_value.first.return_value = None

        mock_embedding = MagicMock()
        db.add = MagicMock()
        db.commit = MagicMock()
        db.refresh = MagicMock()

        result = service.store_agent_embedding(
            db=db,
            agent_id="agent-1",
            description_embedding=[0.1] * 1536,
            capability_embedding=None,
            model_name="text-embedding-3-small",
            agent_name="test-agent",
        )

        db.add.assert_called_once()
        db.commit.assert_called_once()

    def test_update_existing_embedding(self):
        service = AgentEmbeddingService()
        existing = MagicMock()
        db = MagicMock()
        db.query.return_value.filter.return_value.first.return_value = existing

        result = service.store_agent_embedding(
            db=db,
            agent_id="agent-1",
            description_embedding=[0.2] * 1536,
            capability_embedding=[0.3] * 1536,
            model_name="text-embedding-3-small",
            agent_name="updated-agent",
        )

        assert existing.description_embedding == [0.2] * 1536
        assert existing.capability_embedding == [0.3] * 1536
        db.commit.assert_called_once()

    def test_invalid_embedding_raises(self):
        service = AgentEmbeddingService()
        db = MagicMock()

        with pytest.raises(ValueError, match="must be a non-empty list"):
            service.store_agent_embedding(
                db=db,
                agent_id="agent-1",
                description_embedding=None,
                capability_embedding=None,
                model_name="model",
                agent_name="test",
            )

    def test_db_error_raises_runtime(self):
        service = AgentEmbeddingService()
        db = MagicMock()
        db.query.return_value.filter.return_value.first.side_effect = Exception("DB error")

        with pytest.raises(RuntimeError, match="Database operation failed"):
            service.store_agent_embedding(
                db=db,
                agent_id="agent-1",
                description_embedding=[0.1] * 10,
                capability_embedding=None,
                model_name="model",
                agent_name="test",
            )


class TestDeleteAgentEmbedding:
    """Tests for delete_agent_embedding."""

    def test_delete_existing(self):
        service = AgentEmbeddingService()
        existing = MagicMock()
        db = MagicMock()
        db.query.return_value.filter.return_value.first.return_value = existing

        result = service.delete_agent_embedding(db, "agent-1")
        assert result is True
        db.delete.assert_called_once_with(existing)
        db.commit.assert_called_once()

    def test_delete_nonexistent(self):
        service = AgentEmbeddingService()
        db = MagicMock()
        db.query.return_value.filter.return_value.first.return_value = None

        result = service.delete_agent_embedding(db, "nonexistent")
        assert result is False


class TestIndexAgentFireAndForget:
    """Tests for index_agent_fire_and_forget."""

    @pytest.mark.asyncio
    async def test_indexes_existing_agent(self):
        mock_agent = SimpleNamespace(
            id="agent-1",
            name="test-agent",
            description="Test",
            capabilities={},
            config=None,
            tags=[],
            agent_type="generic",
        )

        with patch("mcpgateway.services.agent_embedding_service.AgentEmbeddingService") as MockService, \
             patch("mcpgateway.db.SessionLocal") as MockSession:
            mock_db = MagicMock()
            MockSession.return_value = mock_db
            mock_db.query.return_value.filter.return_value.first.return_value = mock_agent

            mock_service_instance = MagicMock()
            mock_service_instance.embed_and_store_agent = AsyncMock()
            MockService.return_value = mock_service_instance

            await index_agent_fire_and_forget("agent-1")

            mock_service_instance.embed_and_store_agent.assert_called_once_with(mock_db, mock_agent)
            mock_db.close.assert_called_once()

    @pytest.mark.asyncio
    async def test_agent_not_found(self):
        with patch("mcpgateway.services.agent_embedding_service.AgentEmbeddingService"), \
             patch("mcpgateway.db.SessionLocal") as MockSession:
            mock_db = MagicMock()
            MockSession.return_value = mock_db
            mock_db.query.return_value.filter.return_value.first.return_value = None

            await index_agent_fire_and_forget("nonexistent")
            mock_db.close.assert_called_once()


class TestReindexAllAgents:
    """Tests for reindex_all_agents."""

    @pytest.mark.asyncio
    async def test_reindex_success(self):
        agents = [
            SimpleNamespace(id="a1", name="agent1", description="Agent 1",
                          capabilities={}, config=None, tags=[], agent_type="generic"),
            SimpleNamespace(id="a2", name="agent2", description="Agent 2",
                          capabilities={}, config=None, tags=[], agent_type="generic"),
        ]

        mock_db = MagicMock()
        mock_db.query.return_value.filter.return_value.all.return_value = agents

        with patch("mcpgateway.services.agent_embedding_service.AgentEmbeddingService") as MockService:
            mock_service = MagicMock()
            mock_service.embed_and_store_agent = AsyncMock()
            MockService.return_value = mock_service

            result = await reindex_all_agents(mock_db)

        assert result == {"total": 2, "succeeded": 2, "failed": 0}

    @pytest.mark.asyncio
    async def test_reindex_partial_failure(self):
        agents = [
            SimpleNamespace(id="a1", name="agent1", description="Agent 1",
                          capabilities={}, config=None, tags=[], agent_type="generic"),
            SimpleNamespace(id="a2", name="agent2", description="Agent 2",
                          capabilities={}, config=None, tags=[], agent_type="generic"),
        ]

        mock_db = MagicMock()
        mock_db.query.return_value.filter.return_value.all.return_value = agents

        with patch("mcpgateway.services.agent_embedding_service.AgentEmbeddingService") as MockService:
            mock_service = MagicMock()
            mock_service.embed_and_store_agent = AsyncMock(
                side_effect=[None, Exception("Embedding failed")]
            )
            MockService.return_value = mock_service

            result = await reindex_all_agents(mock_db)

        assert result == {"total": 2, "succeeded": 1, "failed": 1}
