# -*- coding: utf-8 -*-
"""Tests for ToolDeprecationService."""

from datetime import datetime, timedelta, timezone
from unittest.mock import AsyncMock, MagicMock, patch

import pytest

from mcpgateway.schemas import BreakingChange, DeprecationReplacement, ToolDeprecationCreate
from mcpgateway.services.tool_deprecation_service import ToolDeprecationService, get_tool_deprecation_service


def _make_tool(tool_id="t1", name="old-tool", deprecation=None, description="A test tool"):
    tool = MagicMock()
    tool.id = tool_id
    tool.name = name
    tool.description = description
    tool.deprecation = deprecation
    tool.input_schema = {"properties": {"path": {}, "encoding": {}}}
    tool.deprecation_status = "active" if deprecation is None else "deprecated"
    return tool


def _make_deprecation(**kwargs):
    dep = MagicMock()
    dep.deprecated_at = datetime(2026, 1, 1, tzinfo=timezone.utc)
    dep.sunset_at = None
    dep.removal_at = None
    dep.reason = "Replaced"
    dep.deprecated_by = "admin"
    dep.replacements = []
    dep.parameter_mapping = None
    dep.migration_guide = None
    dep.breaking_changes = []
    dep.enforcement = "warn"
    for k, v in kwargs.items():
        setattr(dep, k, v)
    return dep


@pytest.fixture
def svc():
    return ToolDeprecationService()


@pytest.fixture
def mock_db():
    db = MagicMock()
    return db


# ---------------------------------------------------------------------------
class TestGetToolDeprecationService:
    def test_returns_singleton(self):
        a = get_tool_deprecation_service()
        b = get_tool_deprecation_service()
        assert a is b


# ---------------------------------------------------------------------------
class TestDeprecateTool:
    @pytest.mark.asyncio
    async def test_deprecates_existing_tool(self, svc, mock_db):
        tool = _make_tool()
        mock_db.get.return_value = tool
        mock_db.flush = MagicMock()
        mock_db.refresh = MagicMock(side_effect=lambda t: setattr(t, "deprecation", _make_deprecation()))
        body = ToolDeprecationCreate(reason="Replaced by new-tool", replacements=[DeprecationReplacement(tool_id="t2", compatibility="full", migration_complexity="low")])

        with patch("mcpgateway.services.tool_deprecation_service.ToolDeprecation") as MockDep:
            dep_instance = _make_deprecation()
            MockDep.return_value = dep_instance
            result = await svc.deprecate_tool(mock_db, "t1", body, author="admin")

        assert result.tool_id == "t1"

    @pytest.mark.asyncio
    async def test_raises_if_tool_not_found(self, svc, mock_db):
        mock_db.get.return_value = None
        body = ToolDeprecationCreate(reason="test")
        with pytest.raises(ValueError, match="not found"):
            await svc.deprecate_tool(mock_db, "missing", body)

    @pytest.mark.asyncio
    async def test_raises_if_already_deprecated(self, svc, mock_db):
        tool = _make_tool(deprecation=_make_deprecation())
        mock_db.get.return_value = tool
        body = ToolDeprecationCreate(reason="test")
        with pytest.raises(ValueError, match="already deprecated"):
            await svc.deprecate_tool(mock_db, "t1", body)

    @pytest.mark.asyncio
    async def test_auto_discovery_called_when_no_replacements(self, svc, mock_db):
        tool = _make_tool()
        mock_db.get.return_value = tool
        mock_db.flush = MagicMock()
        mock_db.refresh = MagicMock(side_effect=lambda t: setattr(t, "deprecation", _make_deprecation()))
        body = ToolDeprecationCreate(reason="No explicit replacements")

        with patch("mcpgateway.services.tool_deprecation_service.ToolDeprecation") as MockDep:
            MockDep.return_value = _make_deprecation()
            with patch("mcpgateway.services.semantic_replacement_service.get_semantic_replacement_service") as mock_srs:
                mock_srs.return_value.find_replacements = AsyncMock(return_value=[])
                await svc.deprecate_tool(mock_db, "t1", body)
                mock_srs.return_value.find_replacements.assert_called_once()

    @pytest.mark.asyncio
    async def test_auto_discovery_failure_does_not_raise(self, svc, mock_db):
        tool = _make_tool()
        mock_db.get.return_value = tool
        mock_db.flush = MagicMock()
        mock_db.refresh = MagicMock(side_effect=lambda t: setattr(t, "deprecation", _make_deprecation()))
        body = ToolDeprecationCreate(reason="No explicit replacements")

        with patch("mcpgateway.services.tool_deprecation_service.ToolDeprecation") as MockDep:
            MockDep.return_value = _make_deprecation()
            with patch("mcpgateway.services.semantic_replacement_service.get_semantic_replacement_service") as mock_srs:
                mock_srs.return_value.find_replacements = AsyncMock(side_effect=RuntimeError("search down"))
                result = await svc.deprecate_tool(mock_db, "t1", body)
                assert result is not None


# ---------------------------------------------------------------------------
class TestGetDeprecation:
    def test_returns_read_for_deprecated_tool(self, svc, mock_db):
        dep = _make_deprecation()
        tool = _make_tool(deprecation=dep)
        mock_db.get.return_value = tool
        result = svc.get_deprecation(mock_db, "t1")
        assert result.tool_id == "t1"

    def test_raises_if_tool_not_found(self, svc, mock_db):
        mock_db.get.return_value = None
        with pytest.raises(ValueError, match="not found"):
            svc.get_deprecation(mock_db, "missing")

    def test_raises_if_not_deprecated(self, svc, mock_db):
        tool = _make_tool()
        mock_db.get.return_value = tool
        with pytest.raises(ValueError, match="not deprecated"):
            svc.get_deprecation(mock_db, "t1")


# ---------------------------------------------------------------------------
class TestListDeprecated:
    def test_returns_list_of_read_schemas(self, svc, mock_db):
        dep = _make_deprecation()
        tool = _make_tool(deprecation=dep)
        mock_db.execute.return_value.scalars.return_value.all.return_value = [tool]
        result = svc.list_deprecated(mock_db)
        assert len(result) == 1
        assert result[0].tool_id == "t1"

    def test_returns_empty_list_when_none(self, svc, mock_db):
        mock_db.execute.return_value.scalars.return_value.all.return_value = []
        result = svc.list_deprecated(mock_db)
        assert result == []


# ---------------------------------------------------------------------------
class TestExtendSunset:
    @pytest.mark.asyncio
    async def test_extends_sunset_date(self, svc, mock_db):
        dep = _make_deprecation()
        tool = _make_tool(deprecation=dep)
        mock_db.get.return_value = tool
        mock_db.flush = MagicMock()
        mock_db.refresh = MagicMock()
        new_date = datetime.now(timezone.utc) + timedelta(days=90)
        result = await svc.extend_sunset(mock_db, "t1", new_date, reason="More time needed")
        assert dep.sunset_at == new_date

    @pytest.mark.asyncio
    async def test_raises_if_date_in_past(self, svc, mock_db):
        dep = _make_deprecation()
        tool = _make_tool(deprecation=dep)
        mock_db.get.return_value = tool
        past = datetime.now(timezone.utc) - timedelta(days=1)
        with pytest.raises(ValueError, match="future"):
            await svc.extend_sunset(mock_db, "t1", past, reason=None)

    @pytest.mark.asyncio
    async def test_raises_if_tool_not_deprecated(self, svc, mock_db):
        tool = _make_tool()
        mock_db.get.return_value = tool
        future = datetime.now(timezone.utc) + timedelta(days=30)
        with pytest.raises(ValueError, match="not deprecated"):
            await svc.extend_sunset(mock_db, "t1", future, reason=None)
