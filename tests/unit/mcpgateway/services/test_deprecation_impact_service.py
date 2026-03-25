# -*- coding: utf-8 -*-
"""Tests for DeprecationImpactService."""

from datetime import datetime, timezone
from unittest.mock import AsyncMock, MagicMock, patch

import pytest

from mcpgateway.services.deprecation_impact_service import DeprecationImpactService, get_deprecation_impact_service


def _make_tool(tool_id="t1", name="my-tool"):
    tool = MagicMock()
    tool.id = tool_id
    tool.name = name
    tool.description = "test tool"
    tool.input_schema = {"properties": {}}
    return tool


@pytest.fixture
def svc():
    return DeprecationImpactService()


@pytest.fixture
def mock_db():
    return MagicMock()


# ---------------------------------------------------------------------------
class TestGetDeprecationImpactService:
    def test_returns_singleton(self):
        a = get_deprecation_impact_service()
        b = get_deprecation_impact_service()
        assert a is b


# ---------------------------------------------------------------------------
class TestCalculateRisk:
    def test_high_risk_on_many_invocations(self):
        assert DeprecationImpactService._calculate_risk(200, 5) == "high"

    def test_high_risk_on_many_users(self):
        assert DeprecationImpactService._calculate_risk(5, 15) == "high"

    def test_medium_risk(self):
        assert DeprecationImpactService._calculate_risk(50, 3) == "medium"

    def test_low_risk(self):
        assert DeprecationImpactService._calculate_risk(5, 1) == "low"


# ---------------------------------------------------------------------------
class TestAnalyze:
    @pytest.mark.asyncio
    async def test_raises_if_tool_not_found(self, svc, mock_db):
        mock_db.get.return_value = None
        with pytest.raises(ValueError, match="not found"):
            await svc.analyze(mock_db, "missing")

    @pytest.mark.asyncio
    async def test_returns_impact_with_counts(self, svc, mock_db):
        tool = _make_tool()
        mock_db.get.return_value = tool

        # Mock invocation count -> 42
        invocation_result = MagicMock()
        invocation_result.scalar_one.return_value = 42

        # Mock distinct users -> ["user1", "user2"]
        user_result = MagicMock()
        user_result.scalars.return_value.all.return_value = ["user1", "user2"]

        mock_db.execute.side_effect = [invocation_result, user_result]

        with patch("mcpgateway.services.semantic_replacement_service.get_semantic_replacement_service") as mock_srs:
            mock_srs.return_value.find_replacements = AsyncMock(return_value=[])
            result = await svc.analyze(mock_db, "t1")

        assert result.tool_id == "t1"
        assert result.invocations_last_30d == 42
        assert result.affected_user_count == 2
        assert set(result.affected_users) == {"user1", "user2"}

    @pytest.mark.asyncio
    async def test_risk_level_reflects_counts(self, svc, mock_db):
        tool = _make_tool()
        mock_db.get.return_value = tool

        invocation_result = MagicMock()
        invocation_result.scalar_one.return_value = 5

        user_result = MagicMock()
        user_result.scalars.return_value.all.return_value = ["u1"]

        mock_db.execute.side_effect = [invocation_result, user_result]

        with patch("mcpgateway.services.semantic_replacement_service.get_semantic_replacement_service") as mock_srs:
            mock_srs.return_value.find_replacements = AsyncMock(return_value=[])
            result = await svc.analyze(mock_db, "t1")

        assert result.risk_level == "low"

    @pytest.mark.asyncio
    async def test_replacement_service_failure_degrades_gracefully(self, svc, mock_db):
        tool = _make_tool()
        mock_db.get.return_value = tool

        invocation_result = MagicMock()
        invocation_result.scalar_one.return_value = 0

        user_result = MagicMock()
        user_result.scalars.return_value.all.return_value = []

        mock_db.execute.side_effect = [invocation_result, user_result]

        with patch("mcpgateway.services.semantic_replacement_service.get_semantic_replacement_service") as mock_srs:
            mock_srs.return_value.find_replacements = AsyncMock(side_effect=RuntimeError("embed down"))
            result = await svc.analyze(mock_db, "t1")

        assert result.recommended_replacements == []

    @pytest.mark.asyncio
    async def test_filters_none_user_ids(self, svc, mock_db):
        tool = _make_tool()
        mock_db.get.return_value = tool

        invocation_result = MagicMock()
        invocation_result.scalar_one.return_value = 3

        user_result = MagicMock()
        user_result.scalars.return_value.all.return_value = ["user1", None, "user2"]

        mock_db.execute.side_effect = [invocation_result, user_result]

        with patch("mcpgateway.services.semantic_replacement_service.get_semantic_replacement_service") as mock_srs:
            mock_srs.return_value.find_replacements = AsyncMock(return_value=[])
            result = await svc.analyze(mock_db, "t1")

        assert None not in result.affected_users
        assert result.affected_user_count == 2
