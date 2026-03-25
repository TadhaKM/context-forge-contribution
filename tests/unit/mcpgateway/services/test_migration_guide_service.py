# -*- coding: utf-8 -*-
"""Tests for MigrationGuideService."""

import json
from unittest.mock import AsyncMock, MagicMock, patch

import pytest

from mcpgateway.services.migration_guide_service import MigrationGuideService, get_migration_guide_service


def _make_tool(tool_id="t1", name="tool", description="does things", properties=None):
    tool = MagicMock()
    tool.id = tool_id
    tool.name = name
    tool.description = description
    tool.input_schema = {"properties": properties or {"a": {}, "b": {}}}
    return tool


@pytest.fixture
def svc():
    return MigrationGuideService()


@pytest.fixture
def mock_db():
    return MagicMock()


@pytest.fixture
def old_tool():
    return _make_tool("old", "legacy-tool", "reads files", {"file_path": {}, "encoding": {}})


@pytest.fixture
def new_tool():
    return _make_tool("new", "secure-reader", "reads files securely", {"path": {}, "charset": {}})


# ---------------------------------------------------------------------------
class TestGetMigrationGuideService:
    def test_returns_singleton(self):
        a = get_migration_guide_service()
        b = get_migration_guide_service()
        assert a is b


# ---------------------------------------------------------------------------
class TestTemplate:
    def test_template_includes_tool_names(self, svc, old_tool, new_tool):
        content = svc._template(old_tool, new_tool, {}, [])
        assert "legacy-tool" in content
        assert "secure-reader" in content

    def test_template_includes_parameter_renames(self, svc, old_tool, new_tool):
        mapping = {"file_path": "path", "encoding": "charset"}
        content = svc._template(old_tool, new_tool, mapping, [])
        assert "file_path" in content
        assert "path" in content

    def test_template_includes_missing_features(self, svc, old_tool, new_tool):
        content = svc._template(old_tool, new_tool, {}, ["binary_mode"])
        assert "binary_mode" in content


# ---------------------------------------------------------------------------
class TestBuildExamples:
    def test_returns_empty_when_no_mapping(self, svc, old_tool, new_tool):
        examples = svc._build_examples(old_tool, new_tool, {})
        assert examples == []

    def test_returns_before_after_example(self, svc, old_tool, new_tool):
        mapping = {"file_path": "path"}
        examples = svc._build_examples(old_tool, new_tool, mapping)
        assert len(examples) == 1
        assert "before" in examples[0]
        assert "after" in examples[0]
        assert examples[0]["before"]["tool"] == "legacy-tool"
        assert examples[0]["after"]["tool"] == "secure-reader"


# ---------------------------------------------------------------------------
class TestGenerateGuide:
    @pytest.mark.asyncio
    async def test_uses_cache_when_available(self, svc, mock_db, old_tool, new_tool):
        cached_guide = {
            "deprecated_tool_id": "old",
            "replacement_tool_id": "new",
            "content": "cached content",
            "examples": [],
            "parameter_mapping": {},
        }
        mock_client = AsyncMock()
        mock_client.get = AsyncMock(return_value=json.dumps(cached_guide))

        with patch("mcpgateway.services.migration_guide_service.get_redis_client", return_value=mock_client):
            result = await svc.generate_guide(mock_db, old_tool, new_tool)

        assert result.content == "cached content"

    @pytest.mark.asyncio
    async def test_falls_back_to_template_when_no_llm(self, svc, mock_db, old_tool, new_tool):
        mock_client = AsyncMock()
        mock_client.get = AsyncMock(return_value=None)
        mock_client.set = AsyncMock()

        with patch("mcpgateway.services.migration_guide_service.get_redis_client", return_value=mock_client):
            with patch("mcpgateway.services.migration_guide_service.MigrationGuideService._try_llm_generation", new_callable=AsyncMock) as mock_llm:
                mock_llm.return_value = "## template content"
                result = await svc.generate_guide(mock_db, old_tool, new_tool)

        assert result.deprecated_tool_id == "old"
        assert result.replacement_tool_id == "new"
        assert "template content" in result.content

    @pytest.mark.asyncio
    async def test_redis_failure_does_not_raise(self, svc, mock_db, old_tool, new_tool):
        with patch("mcpgateway.services.migration_guide_service.get_redis_client", side_effect=RuntimeError("redis down")):
            with patch.object(svc, "_try_llm_generation", new_callable=AsyncMock) as mock_llm:
                mock_llm.return_value = "fallback"
                result = await svc.generate_guide(mock_db, old_tool, new_tool)
        assert result is not None


# ---------------------------------------------------------------------------
class TestTryLlmGeneration:
    @pytest.mark.asyncio
    async def test_returns_template_when_no_models(self, svc, mock_db, old_tool, new_tool):
        with patch("mcpgateway.services.llm_provider_service.LLMProviderService") as MockProv:
            MockProv.return_value.list_models.return_value = ([], 0)
            result = await svc._try_llm_generation(mock_db, old_tool, new_tool, {}, [])
        assert "legacy-tool" in result

    @pytest.mark.asyncio
    async def test_returns_template_on_llm_error(self, svc, mock_db, old_tool, new_tool):
        with patch("mcpgateway.services.llm_provider_service.LLMProviderService") as MockProv:
            MockProv.return_value.list_models.return_value = ([MagicMock(id="m1")], 1)
            with patch("mcpgateway.services.llm_proxy_service.LLMProxyService") as MockProxy:
                MockProxy.return_value.chat_completion = AsyncMock(side_effect=RuntimeError("timeout"))
                result = await svc._try_llm_generation(mock_db, old_tool, new_tool, {}, [])
        assert "legacy-tool" in result
