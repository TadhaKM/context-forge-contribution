# -*- coding: utf-8 -*-
"""Unit tests for the tool chain registry service.

Copyright 2025
SPDX-License-Identifier: Apache-2.0
"""

import tempfile
from datetime import datetime, timezone
from pathlib import Path
from unittest.mock import MagicMock, patch

import pytest
import yaml

from mcpgateway.tool_chains.registry import ToolChainRegistryService, get_tool_chain_registry_service
from mcpgateway.tool_chains.schemas import (
    ToolChainStepDef,
    ToolChainTemplateDef,
)


def _make_template_def(**overrides) -> ToolChainTemplateDef:
    """Create a minimal valid ToolChainTemplateDef for testing."""
    from mcpgateway.tool_chains.schemas import ToolChainParameterDef

    defaults = {
        "name": "test-template",
        "version": "1.0.0",
        "description": "A test template",
        "author": "tester@example.com",
        "category": "testing",
        "tags": ["test", "unit"],
        "parameters": [
            ToolChainParameterDef(name="param1", type="string", required=True),
        ],
        "steps": [
            ToolChainStepDef(
                step_id="s1",
                tool_name="tool_a",
                arguments={"input": "{{param1}}"},
            ),
        ],
        "execution_mode": "sequential",
    }
    defaults.update(overrides)
    return ToolChainTemplateDef(**defaults)


def _make_db_row(**overrides):
    """Create a mock DB row resembling ToolChainTemplate."""
    now = datetime.now(timezone.utc)
    defaults = {
        "id": "row-id-1",
        "name": "test-template",
        "version": "1.0.0",
        "description": "A test template",
        "author": "tester@example.com",
        "category": "testing",
        "tags": ["test"],
        "visibility": "private",
        "is_builtin": False,
        "forked_from": None,
        "usage_count": 0,
        "quality_score": None,
        "enabled": True,
        "template_json": _make_template_def().model_dump(),
        "created_at": now,
        "updated_at": now,
    }
    defaults.update(overrides)
    row = MagicMock()
    for k, v in defaults.items():
        setattr(row, k, v)
    return row


@pytest.fixture
def registry():
    return ToolChainRegistryService()


@pytest.fixture
def mock_db():
    return MagicMock()


class TestCreateTemplate:
    def test_create_success(self, registry, mock_db):
        template_def = _make_template_def()
        # query().filter().first() returns None (no duplicate)
        mock_db.query.return_value.filter.return_value.first.return_value = None
        mock_db.add = MagicMock()
        mock_db.flush = MagicMock()

        with patch("mcpgateway.db.ToolChainTemplate") as MockModel:
            mock_row = MagicMock()
            mock_row.id = "new-id-123"
            MockModel.return_value = mock_row

            result = registry.create_template(mock_db, template_def, author="author@test.com")

        assert result == "new-id-123"
        mock_db.add.assert_called_once()
        mock_db.flush.assert_called_once()

    def test_create_validation_error(self, registry, mock_db):
        """Template with invalid version should fail validation."""
        template_def = _make_template_def(version="bad-version")
        with pytest.raises(ValueError, match="validation failed"):
            registry.create_template(mock_db, template_def)

    def test_create_duplicate_raises(self, registry, mock_db):
        template_def = _make_template_def()
        # First call: query for uniqueness check returns existing
        mock_query = MagicMock()
        mock_db.query.return_value = mock_query
        mock_filter = MagicMock()
        mock_query.filter.return_value = mock_filter
        mock_filter.first.return_value = MagicMock()  # existing row

        with patch("mcpgateway.db.ToolChainTemplate"):
            with pytest.raises(ValueError, match="already exists"):
                registry.create_template(mock_db, template_def)


class TestGetTemplate:
    def test_get_by_id_found(self, registry, mock_db):
        row = _make_db_row()
        mock_db.query.return_value.filter.return_value.first.return_value = row

        with patch("mcpgateway.db.ToolChainTemplate"):
            result = registry.get_template(mock_db, "row-id-1")

        assert result is not None
        assert result["id"] == "row-id-1"
        assert result["name"] == "test-template"

    def test_get_by_id_not_found(self, registry, mock_db):
        mock_db.query.return_value.filter.return_value.first.return_value = None

        with patch("mcpgateway.db.ToolChainTemplate"):
            result = registry.get_template(mock_db, "nonexistent")
        assert result is None

    def test_get_by_name(self, registry, mock_db):
        row = _make_db_row()
        mock_db.query.return_value.filter.return_value.order_by.return_value.first.return_value = row

        with patch("mcpgateway.db.ToolChainTemplate"):
            result = registry.get_template_by_name(mock_db, "test-template")

        assert result is not None
        assert result["name"] == "test-template"

    def test_get_by_name_and_version(self, registry, mock_db):
        row = _make_db_row()
        mock_db.query.return_value.filter.return_value.filter.return_value.first.return_value = row

        with patch("mcpgateway.db.ToolChainTemplate"):
            result = registry.get_template_by_name(mock_db, "test-template", version="1.0.0")

        assert result is not None

    def test_get_by_name_not_found(self, registry, mock_db):
        mock_db.query.return_value.filter.return_value.order_by.return_value.first.return_value = None

        with patch("mcpgateway.db.ToolChainTemplate"):
            result = registry.get_template_by_name(mock_db, "nonexistent")
        assert result is None


class TestListTemplates:
    def test_list_all(self, registry, mock_db):
        rows = [_make_db_row(id="r1", tags=[]), _make_db_row(id="r2", tags=[])]
        query_mock = MagicMock()
        mock_db.query.return_value.filter.return_value = query_mock
        query_mock.count.return_value = 2
        query_mock.order_by.return_value.offset.return_value.limit.return_value.all.return_value = rows

        with patch("mcpgateway.db.ToolChainTemplate"):
            result = registry.list_templates(mock_db)

        assert result["total_count"] == 2
        assert len(result["templates"]) == 2
        assert result["has_more"] is False

    def test_list_with_tag_filter(self, registry, mock_db):
        rows = [
            _make_db_row(id="r1", tags=["devops", "ci"]),
            _make_db_row(id="r2", tags=["testing"]),
        ]
        query_mock = MagicMock()
        mock_db.query.return_value.filter.return_value = query_mock
        query_mock.count.return_value = 2
        query_mock.order_by.return_value.offset.return_value.limit.return_value.all.return_value = rows

        with patch("mcpgateway.db.ToolChainTemplate"):
            result = registry.list_templates(mock_db, tags=["devops"])

        # Only the row with "devops" tag should pass
        assert len(result["templates"]) == 1
        assert result["templates"][0]["id"] == "r1"

    def test_list_with_search_filter(self, registry, mock_db):
        query_mock = MagicMock()
        filter_mock = MagicMock()
        mock_db.query.return_value.filter.return_value = query_mock
        query_mock.filter.return_value = filter_mock
        filter_mock.count.return_value = 0
        filter_mock.order_by.return_value.offset.return_value.limit.return_value.all.return_value = []

        with patch("mcpgateway.db.ToolChainTemplate"), \
             patch("mcpgateway.tool_chains.registry.or_", return_value=MagicMock()):
            result = registry.list_templates(mock_db, search="pipeline")
        assert result["total_count"] == 0


class TestUpdateTemplate:
    def test_update_success(self, registry, mock_db):
        row = _make_db_row()
        mock_db.query.return_value.filter.return_value.first.return_value = row

        with patch("mcpgateway.db.ToolChainTemplate"):
            result = registry.update_template(mock_db, "row-id-1", {"description": "updated"})

        assert result is True
        assert row.description == "updated"

    def test_update_not_found(self, registry, mock_db):
        mock_db.query.return_value.filter.return_value.first.return_value = None

        with patch("mcpgateway.db.ToolChainTemplate"):
            result = registry.update_template(mock_db, "nonexistent", {"description": "x"})
        assert result is False

    def test_update_ignores_disallowed_fields(self, registry, mock_db):
        row = _make_db_row(name="original")
        mock_db.query.return_value.filter.return_value.first.return_value = row

        with patch("mcpgateway.db.ToolChainTemplate"):
            registry.update_template(mock_db, "row-id-1", {"name": "hacked", "description": "ok"})

        assert row.name == "original"  # name not in allowed_fields
        assert row.description == "ok"


class TestDeleteTemplate:
    def test_delete_success(self, registry, mock_db):
        row = _make_db_row()
        mock_db.query.return_value.filter.return_value.first.return_value = row

        with patch("mcpgateway.db.ToolChainTemplate"):
            result = registry.delete_template(mock_db, "row-id-1")

        assert result is True
        mock_db.delete.assert_called_once_with(row)
        mock_db.flush.assert_called_once()

    def test_delete_not_found(self, registry, mock_db):
        mock_db.query.return_value.filter.return_value.first.return_value = None

        with patch("mcpgateway.db.ToolChainTemplate"):
            result = registry.delete_template(mock_db, "nonexistent")
        assert result is False


class TestForkTemplate:
    def test_fork_success(self, registry, mock_db):
        source_row = _make_db_row(id="source-id")
        mock_db.query.return_value.filter.return_value.first.return_value = source_row

        with patch("mcpgateway.db.ToolChainTemplate") as MockModel:
            fork_row = MagicMock()
            fork_row.id = "fork-id"
            MockModel.return_value = fork_row

            result = registry.fork_template(mock_db, "source-id", "my-fork", "forker@test.com")

        assert result == "fork-id"
        mock_db.add.assert_called_once()

    def test_fork_not_found(self, registry, mock_db):
        mock_db.query.return_value.filter.return_value.first.return_value = None

        with patch("mcpgateway.db.ToolChainTemplate"):
            result = registry.fork_template(mock_db, "nonexistent", "fork", "user@test.com")
        assert result is None


class TestPublishTemplate:
    def test_publish_organization(self, registry, mock_db):
        row = _make_db_row()
        mock_db.query.return_value.filter.return_value.first.return_value = row

        with patch("mcpgateway.db.ToolChainTemplate"):
            result = registry.publish_template(mock_db, "row-id-1", "organization")

        assert result is True
        assert row.visibility == "organization"

    def test_publish_invalid_visibility(self, registry, mock_db):
        with pytest.raises(ValueError, match="Invalid visibility"):
            registry.publish_template(mock_db, "row-id-1", "invalid")

    def test_publish_not_found(self, registry, mock_db):
        mock_db.query.return_value.filter.return_value.first.return_value = None

        with patch("mcpgateway.db.ToolChainTemplate"):
            result = registry.publish_template(mock_db, "nonexistent", "public")
        assert result is False


class TestIncrementUsageCount:
    def test_increment(self, registry, mock_db):
        row = _make_db_row(usage_count=5)
        mock_db.query.return_value.filter.return_value.first.return_value = row

        with patch("mcpgateway.db.ToolChainTemplate"):
            registry.increment_usage_count(mock_db, "row-id-1")

        assert row.usage_count == 6
        mock_db.flush.assert_called_once()

    def test_increment_from_none(self, registry, mock_db):
        row = _make_db_row(usage_count=None)
        mock_db.query.return_value.filter.return_value.first.return_value = row

        with patch("mcpgateway.db.ToolChainTemplate"):
            registry.increment_usage_count(mock_db, "row-id-1")

        assert row.usage_count == 1

    def test_increment_not_found(self, registry, mock_db):
        mock_db.query.return_value.filter.return_value.first.return_value = None

        with patch("mcpgateway.db.ToolChainTemplate"):
            registry.increment_usage_count(mock_db, "nonexistent")


class TestLoadBuiltinTemplates:
    def test_load_from_directory(self, registry, mock_db):
        """Test loading YAML templates from the builtin directory."""
        template_data = _make_template_def(name="builtin-test").model_dump()
        yaml_content = yaml.dump(template_data, default_flow_style=False)

        with tempfile.TemporaryDirectory() as tmpdir:
            yaml_path = Path(tmpdir) / "test_builtin.yaml"
            yaml_path.write_text(yaml_content, encoding="utf-8")

            # No existing template
            mock_db.query.return_value.filter.return_value.first.return_value = None

            with patch("mcpgateway.tool_chains.registry.BUILTIN_DIR", Path(tmpdir)):
                with patch("mcpgateway.db.ToolChainTemplate") as MockModel:
                    MockModel.return_value = MagicMock()
                    count = registry.load_builtin_templates(mock_db)

            assert count == 1
            mock_db.add.assert_called_once()
            mock_db.flush.assert_called_once()

    def test_load_skips_existing(self, registry, mock_db):
        """Already-existing templates should be skipped."""
        template_data = _make_template_def(name="existing").model_dump()
        yaml_content = yaml.dump(template_data, default_flow_style=False)

        with tempfile.TemporaryDirectory() as tmpdir:
            yaml_path = Path(tmpdir) / "existing.yaml"
            yaml_path.write_text(yaml_content, encoding="utf-8")

            # Existing row found
            mock_db.query.return_value.filter.return_value.first.return_value = MagicMock()

            with patch("mcpgateway.tool_chains.registry.BUILTIN_DIR", Path(tmpdir)):
                with patch("mcpgateway.db.ToolChainTemplate"):
                    count = registry.load_builtin_templates(mock_db)

            assert count == 0

    def test_load_missing_directory(self, registry, mock_db):
        """Non-existent builtin dir returns 0."""
        with patch("mcpgateway.tool_chains.registry.BUILTIN_DIR", Path("/nonexistent/path")):
            count = registry.load_builtin_templates(mock_db)
        assert count == 0

    def test_load_invalid_yaml_skipped(self, registry, mock_db):
        """Invalid YAML files should be skipped with a warning, not crash."""
        with tempfile.TemporaryDirectory() as tmpdir:
            bad_path = Path(tmpdir) / "bad.yaml"
            bad_path.write_text("not: valid: yaml: [", encoding="utf-8")

            with patch("mcpgateway.tool_chains.registry.BUILTIN_DIR", Path(tmpdir)):
                with patch("mcpgateway.db.ToolChainTemplate"):
                    count = registry.load_builtin_templates(mock_db)

            assert count == 0


class TestRowToDict:
    def test_row_to_dict_full(self, registry):
        row = _make_db_row()
        result = registry._row_to_dict(row)

        assert result["id"] == "row-id-1"
        assert result["name"] == "test-template"
        assert result["version"] == "1.0.0"
        assert result["visibility"] == "private"
        assert result["is_builtin"] is False
        assert result["enabled"] is True
        assert isinstance(result["tags"], list)
        assert result["created_at"] is not None

    def test_row_to_dict_none_tags(self, registry):
        row = _make_db_row(tags=None)
        result = registry._row_to_dict(row)
        assert result["tags"] == []

    def test_row_to_dict_none_created_at(self, registry):
        row = _make_db_row(created_at=None)
        result = registry._row_to_dict(row)
        assert result["created_at"] is None


class TestVisibilityEnforcement:
    def test_list_with_visibility_filter(self, registry, mock_db):
        """When visibility is set, only templates with that visibility are returned."""
        rows = [_make_db_row(id="r1", visibility="public", tags=[])]
        query_mock = MagicMock()
        # enabled filter -> first query_mock
        mock_db.query.return_value.filter.return_value = query_mock
        # visibility filter -> second filter call
        vis_mock = MagicMock()
        query_mock.filter.return_value = vis_mock
        vis_mock.count.return_value = 1
        vis_mock.order_by.return_value.offset.return_value.limit.return_value.all.return_value = rows

        with patch("mcpgateway.db.ToolChainTemplate"):
            result = registry.list_templates(mock_db, visibility="public")

        assert result["total_count"] == 1

    def test_list_with_requesting_user(self, registry, mock_db):
        """When requesting_user is set, private templates are filtered to user's own."""
        rows = [_make_db_row(id="r1", tags=[])]
        query_mock = MagicMock()
        mock_db.query.return_value.filter.return_value = query_mock
        user_filter_mock = MagicMock()
        query_mock.filter.return_value = user_filter_mock
        user_filter_mock.count.return_value = 1
        user_filter_mock.order_by.return_value.offset.return_value.limit.return_value.all.return_value = rows

        with patch("mcpgateway.db.ToolChainTemplate"), \
             patch("mcpgateway.tool_chains.registry.or_", return_value=MagicMock()):
            result = registry.list_templates(mock_db, requesting_user="user@test.com")

        assert result["total_count"] == 1


class TestQualityScoring:
    def test_full_quality_template(self, registry):
        """A well-documented template with usage should score high."""
        template_dict = {
            "description": "Full template",
            "author": "author@test.com",
            "category": "testing",
            "tags": ["test"],
            "usage_count": 100,
            "template_json": {
                "parameters": [
                    {"name": "p1", "description": "First param"},
                    {"name": "p2", "description": "Second param"},
                ],
                "steps": [
                    {"step_id": "s1", "tool_name": "t1"},
                    {"step_id": "s2", "tool_name": "t2"},
                ],
                "output_mapping": [{"key": "result", "source": "s2.output"}],
                "error_handling": {"default_on_error": "continue"},
            },
        }
        score = registry.compute_quality_score(template_dict)
        assert score >= 0.85  # Should score very high

    def test_minimal_quality_template(self, registry):
        """A bare-bones template should score low."""
        template_dict = {
            "template_json": {
                "steps": [{"step_id": "s1", "tool_name": "t1"}],
            },
        }
        score = registry.compute_quality_score(template_dict)
        assert score <= 0.15

    def test_quality_score_range(self, registry):
        """Score should always be between 0.0 and 1.0."""
        template_dict = {
            "description": "x",
            "author": "a",
            "category": "c",
            "tags": ["t"],
            "usage_count": 1000000,
            "template_json": {
                "parameters": [{"name": "p", "description": "d"}],
                "steps": [{"step_id": "s1"}, {"step_id": "s2"}],
                "output_mapping": [{"key": "k", "source": "s"}],
                "error_handling": {"default_on_error": "fail"},
            },
        }
        score = registry.compute_quality_score(template_dict)
        assert 0.0 <= score <= 1.0

    def test_quality_no_usage(self, registry):
        """Zero usage should not contribute to score."""
        template_dict = {
            "usage_count": 0,
            "template_json": {"steps": [{"step_id": "s1"}]},
        }
        score = registry.compute_quality_score(template_dict)
        assert score == 0.0

    def test_update_quality_score(self, registry, mock_db):
        """update_quality_score should persist the computed score."""
        row = _make_db_row(usage_count=10)
        mock_db.query.return_value.filter.return_value.first.return_value = row

        with patch("mcpgateway.db.ToolChainTemplate"):
            score = registry.update_quality_score(mock_db, "row-id-1")

        assert score is not None
        assert 0.0 <= score <= 1.0
        assert row.quality_score == score
        mock_db.flush.assert_called()

    def test_update_quality_score_not_found(self, registry, mock_db):
        mock_db.query.return_value.filter.return_value.first.return_value = None

        with patch("mcpgateway.db.ToolChainTemplate"):
            result = registry.update_quality_score(mock_db, "nonexistent")
        assert result is None


class TestSingleton:
    def test_get_tool_chain_registry_service_returns_same_instance(self):
        import mcpgateway.tool_chains.registry as reg_module

        reg_module._registry_service = None
        svc1 = get_tool_chain_registry_service()
        svc2 = get_tool_chain_registry_service()
        assert svc1 is svc2
        reg_module._registry_service = None  # cleanup
