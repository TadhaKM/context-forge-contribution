# -*- coding: utf-8 -*-
"""Tests for SemanticReplacementService."""

from unittest.mock import AsyncMock, MagicMock, patch

import pytest

from mcpgateway.services.semantic_replacement_service import SemanticReplacementService, get_semantic_replacement_service


def _make_tool(tool_id="t1", name="tool-a", description="does stuff", properties=None):
    tool = MagicMock()
    tool.id = tool_id
    tool.name = name
    tool.description = description
    tool.input_schema = {"properties": properties if properties is not None else {"path": {}, "encoding": {}}}
    return tool


@pytest.fixture
def svc():
    return SemanticReplacementService()


@pytest.fixture
def mock_db():
    return MagicMock()


# ---------------------------------------------------------------------------
class TestGetSemanticReplacementService:
    def test_returns_singleton(self):
        a = get_semantic_replacement_service()
        b = get_semantic_replacement_service()
        assert a is b


# ---------------------------------------------------------------------------
class TestAnalyzeCompatibility:
    def test_full_match_returns_score_one(self, svc):
        old = _make_tool(properties={"a": {}, "b": {}})
        new = _make_tool(properties={"a": {}, "b": {}})
        result = svc._analyze_compatibility(old, new)
        assert result["score"] == 1.0
        assert result["missing_features"] == []
        assert result["parameter_mapping"] == {"a": "a", "b": "b"}

    def test_partial_match_returns_fractional_score(self, svc):
        old = _make_tool(properties={"a": {}, "b": {}})
        new = _make_tool(properties={"a": {}, "c": {}})
        result = svc._analyze_compatibility(old, new)
        assert result["score"] == 0.5
        assert "b" in result["missing_features"]
        assert "a" in result["parameter_mapping"]

    def test_no_old_params_returns_one(self, svc):
        old = _make_tool(properties={})
        new = _make_tool(properties={"a": {}})
        result = svc._analyze_compatibility(old, new)
        assert result["score"] == 1.0

    def test_no_new_params_all_missing(self, svc):
        old = _make_tool(properties={"a": {}, "b": {}})
        new = _make_tool(properties={})
        result = svc._analyze_compatibility(old, new)
        assert result["score"] == 0.0
        assert set(result["missing_features"]) == {"a", "b"}


# ---------------------------------------------------------------------------
class TestFindReplacements:
    @pytest.mark.asyncio
    async def test_explicit_replacements_included(self, svc, mock_db):
        deprecated = _make_tool("old", properties={"path": {}})
        replacement = _make_tool("new", "new-tool", properties={"path": {}})
        mock_db.get.side_effect = lambda cls, tid: replacement if tid == "new" else None

        candidates = await svc.find_replacements(mock_db, deprecated, explicit_replacement_ids=["new"])
        assert len(candidates) == 1
        assert candidates[0].tool_id == "new"
        assert candidates[0].source == "explicit"
        assert candidates[0].similarity_score == 1.0

    @pytest.mark.asyncio
    async def test_missing_explicit_replacement_skipped(self, svc, mock_db):
        deprecated = _make_tool("old")
        mock_db.get.return_value = None
        candidates = await svc.find_replacements(mock_db, deprecated, explicit_replacement_ids=["ghost"])
        assert len(candidates) == 0

    @pytest.mark.asyncio
    async def test_semantic_search_candidates_added(self, svc, mock_db):
        from mcpgateway.schemas import ToolSearchResult  # pylint: disable=import-outside-toplevel

        deprecated = _make_tool("old", description="file reader")
        replacement = _make_tool("sem", "sem-tool", properties={"path": {}})

        mock_db.get.return_value = None  # explicit list is empty
        sem_result = ToolSearchResult(tool_name="sem-tool", description="similar", similarity_score=0.85)

        row_mock = MagicMock()
        row_mock.scalar_one_or_none.return_value = replacement
        mock_db.execute.return_value = row_mock

        with patch("mcpgateway.services.semantic_search_service.get_semantic_search_service") as mock_sss:
            mock_sss.return_value.search_tools = AsyncMock(return_value=[sem_result])
            candidates = await svc.find_replacements(mock_db, deprecated)

        assert any(c.source == "semantic" for c in candidates)

    @pytest.mark.asyncio
    async def test_semantic_search_failure_degrades_gracefully(self, svc, mock_db):
        deprecated = _make_tool("old", description="reader")

        with patch("mcpgateway.services.semantic_search_service.get_semantic_search_service") as mock_sss:
            mock_sss.return_value.search_tools = AsyncMock(side_effect=RuntimeError("embed down"))
            candidates = await svc.find_replacements(mock_db, deprecated)

        assert candidates == []

    @pytest.mark.asyncio
    async def test_deprecated_tool_not_in_candidates(self, svc, mock_db):
        deprecated = _make_tool("old", description="something")

        with patch("mcpgateway.services.semantic_search_service.get_semantic_search_service") as mock_sss:
            mock_sss.return_value.search_tools = AsyncMock(return_value=[])
            candidates = await svc.find_replacements(mock_db, deprecated)

        assert not any(c.tool_id == "old" for c in candidates)

    @pytest.mark.asyncio
    async def test_results_sorted_by_compatibility_score(self, svc, mock_db):
        deprecated = _make_tool("old", description="file reader", properties={"a": {}, "b": {}})
        r1 = _make_tool("r1", "r1", properties={"a": {}})      # score 0.5
        r2 = _make_tool("r2", "r2", properties={"a": {}, "b": {}})  # score 1.0

        mock_db.get.side_effect = lambda cls, tid: {"r1": r1, "r2": r2}.get(tid)

        candidates = await svc.find_replacements(mock_db, deprecated, explicit_replacement_ids=["r1", "r2"])
        scores = [c.compatibility_score for c in candidates]
        assert scores == sorted(scores, reverse=True)
