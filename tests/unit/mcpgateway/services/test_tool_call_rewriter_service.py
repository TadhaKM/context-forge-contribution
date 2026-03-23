# -*- coding: utf-8 -*-
"""Tests for ToolCallRewriterService."""

import pytest

from mcpgateway.schemas import ToolCallRewriteRequest
from mcpgateway.services.tool_call_rewriter_service import ToolCallRewriterService, get_tool_call_rewriter_service


def _make_deprecation(replacements=None, parameter_mapping=None):
    dep = type(
        "Dep",
        (),
        {
            "replacements": replacements,
            "parameter_mapping": parameter_mapping,
        },
    )()
    return dep


@pytest.fixture
def svc():
    return ToolCallRewriterService()


# ---------------------------------------------------------------------------
class TestGetToolCallRewriterService:
    def test_returns_singleton(self):
        a = get_tool_call_rewriter_service()
        b = get_tool_call_rewriter_service()
        assert a is b


# ---------------------------------------------------------------------------
class TestRewrite:
    def test_renames_mapped_parameter(self, svc):
        req = ToolCallRewriteRequest(tool_id="old", args={"file_path": "/tmp/f.txt", "encoding": "utf-8"})
        dep = _make_deprecation(
            replacements=[{"tool_id": "new", "compatibility": "full", "migration_complexity": "low", "missing_features": []}],
            parameter_mapping={"new": {"file_path": "path", "encoding": "charset"}},
        )
        result = svc.rewrite(req, dep)
        assert result.rewritten.tool_id == "new"
        assert result.rewritten.args == {"path": "/tmp/f.txt", "charset": "utf-8"}
        assert result.complete is True
        assert result.status == "success"

    def test_passes_through_unmapped_param(self, svc):
        req = ToolCallRewriteRequest(tool_id="old", args={"file_path": "/f"})
        dep = _make_deprecation(
            replacements=[{"tool_id": "new", "compatibility": "partial", "migration_complexity": "medium", "missing_features": []}],
            parameter_mapping={"new": {}},
        )
        result = svc.rewrite(req, dep)
        assert "file_path" in result.rewritten.args

    def test_injects_default_values(self, svc):
        req = ToolCallRewriteRequest(tool_id="old", args={"path": "/f"})
        dep = _make_deprecation(
            replacements=[{"tool_id": "new", "compatibility": "full", "migration_complexity": "low", "missing_features": []}],
            parameter_mapping={"new": {"path": "path", "_defaults": {"security_context": "user"}}},
        )
        result = svc.rewrite(req, dep)
        assert result.rewritten.args.get("security_context") == "user"
        assert "Injected default" in result.warnings[0]

    def test_no_replacements_returns_incomplete(self, svc):
        req = ToolCallRewriteRequest(tool_id="old", args={"a": 1})
        dep = _make_deprecation(replacements=[], parameter_mapping=None)
        result = svc.rewrite(req, dep)
        assert result.complete is False
        assert result.status == "incomplete"
        assert result.rewritten is None

    def test_preview_mode_sets_preview_status(self, svc):
        req = ToolCallRewriteRequest(tool_id="old", args={"path": "/f"})
        dep = _make_deprecation(
            replacements=[{"tool_id": "new", "compatibility": "full", "migration_complexity": "low", "missing_features": []}],
            parameter_mapping={"new": {"path": "path"}},
        )
        result = svc.rewrite(req, dep, preview=True)
        assert result.status == "preview"

    def test_original_preserved_in_result(self, svc):
        req = ToolCallRewriteRequest(tool_id="old", args={"x": 42})
        dep = _make_deprecation(
            replacements=[{"tool_id": "new", "compatibility": "full", "migration_complexity": "low", "missing_features": []}],
            parameter_mapping={"new": {"x": "y"}},
        )
        result = svc.rewrite(req, dep)
        assert result.original.args == {"x": 42}

    def test_replacement_id_taken_from_first_replacement(self, svc):
        req = ToolCallRewriteRequest(tool_id="old", args={})
        dep = _make_deprecation(
            replacements=[
                {"tool_id": "primary", "compatibility": "full", "migration_complexity": "low", "missing_features": []},
                {"tool_id": "secondary", "compatibility": "partial", "migration_complexity": "medium", "missing_features": []},
            ],
            parameter_mapping={},
        )
        result = svc.rewrite(req, dep)
        assert result.rewritten.tool_id == "primary"
