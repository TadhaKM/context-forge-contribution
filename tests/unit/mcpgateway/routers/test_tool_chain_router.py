# -*- coding: utf-8 -*-
"""Unit tests for the tool chain REST API router.

Copyright 2025
SPDX-License-Identifier: Apache-2.0
"""

from unittest.mock import AsyncMock, MagicMock, patch

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient

from mcpgateway.middleware.rbac import get_current_user_with_permissions
from mcpgateway.routers.tool_chain_router import router


def _fake_auth():
    return {"email": "test@example.com", "role": "platform_admin", "teams": ["team1"]}


def _fake_db():
    return MagicMock()


@pytest.fixture
def app():
    from mcpgateway.db import get_db

    test_app = FastAPI()
    test_app.include_router(router)
    test_app.dependency_overrides[get_current_user_with_permissions] = _fake_auth
    test_app.dependency_overrides[get_db] = _fake_db
    return test_app


@pytest.fixture
def client(app):
    return TestClient(app)


SAMPLE_TEMPLATE_DICT = {
    "id": "tmpl-1",
    "name": "test-chain",
    "version": "1.0.0",
    "description": "Test chain",
    "author": "test@example.com",
    "category": "testing",
    "tags": ["test"],
    "visibility": "private",
    "is_builtin": False,
    "forked_from": None,
    "usage_count": 0,
    "quality_score": None,
    "enabled": True,
    "template_json": {
        "name": "test-chain",
        "version": "1.0.0",
        "steps": [{"step_id": "s1", "tool_name": "tool_a", "arguments": {}}],
        "execution_mode": "sequential",
    },
    "created_at": "2025-01-01T00:00:00+00:00",
    "updated_at": "2025-01-01T00:00:00+00:00",
}


class TestCreateTemplate:
    @patch("mcpgateway.tool_chains.registry.get_tool_chain_registry_service")
    def test_create_success(self, mock_get_reg, client):
        mock_reg = MagicMock()
        mock_reg.create_template.return_value = "tmpl-1"
        mock_reg.get_template.return_value = SAMPLE_TEMPLATE_DICT
        mock_get_reg.return_value = mock_reg

        resp = client.post(
            "/api/v1/tool-chains/",
            json={
                "name": "test-chain",
                "version": "1.0.0",
                "description": "Test chain",
                "template": {
                    "steps": [{"step_id": "s1", "tool_name": "tool_a", "arguments": {}}],
                    "execution_mode": "sequential",
                },
            },
        )

        assert resp.status_code == 201
        data = resp.json()
        assert data["id"] == "tmpl-1"
        assert data["name"] == "test-chain"

    @patch("mcpgateway.tool_chains.registry.get_tool_chain_registry_service")
    def test_create_validation_error(self, mock_get_reg, client):
        mock_reg = MagicMock()
        mock_reg.create_template.side_effect = ValueError("Template validation failed: bad version")
        mock_get_reg.return_value = mock_reg

        resp = client.post(
            "/api/v1/tool-chains/",
            json={
                "name": "bad-chain",
                "template": {
                    "steps": [{"step_id": "s1", "tool_name": "t", "arguments": {}}],
                },
            },
        )

        assert resp.status_code == 400
        assert "validation failed" in resp.json()["detail"]


class TestListTemplates:
    @patch("mcpgateway.tool_chains.registry.get_tool_chain_registry_service")
    def test_list_success(self, mock_get_reg, client):
        mock_reg = MagicMock()
        mock_reg.list_templates.return_value = {
            "templates": [SAMPLE_TEMPLATE_DICT],
            "total_count": 1,
            "has_more": False,
        }
        mock_get_reg.return_value = mock_reg

        resp = client.get("/api/v1/tool-chains/")

        assert resp.status_code == 200
        data = resp.json()
        assert data["total_count"] == 1
        assert len(data["templates"]) == 1

    @patch("mcpgateway.tool_chains.registry.get_tool_chain_registry_service")
    def test_list_with_filters(self, mock_get_reg, client):
        mock_reg = MagicMock()
        mock_reg.list_templates.return_value = {
            "templates": [],
            "total_count": 0,
            "has_more": False,
        }
        mock_get_reg.return_value = mock_reg

        resp = client.get("/api/v1/tool-chains/?category=testing&tags=ci,cd&search=deploy&limit=10")

        assert resp.status_code == 200
        mock_reg.list_templates.assert_called_once()


class TestGetTemplate:
    @patch("mcpgateway.tool_chains.registry.get_tool_chain_registry_service")
    def test_get_found(self, mock_get_reg, client):
        mock_reg = MagicMock()
        mock_reg.get_template.return_value = SAMPLE_TEMPLATE_DICT
        mock_get_reg.return_value = mock_reg

        resp = client.get("/api/v1/tool-chains/tmpl-1")

        assert resp.status_code == 200
        assert resp.json()["id"] == "tmpl-1"

    @patch("mcpgateway.tool_chains.registry.get_tool_chain_registry_service")
    def test_get_not_found(self, mock_get_reg, client):
        mock_reg = MagicMock()
        mock_reg.get_template.return_value = None
        mock_get_reg.return_value = mock_reg

        resp = client.get("/api/v1/tool-chains/nonexistent")

        assert resp.status_code == 404


class TestUpdateTemplate:
    @patch("mcpgateway.tool_chains.registry.get_tool_chain_registry_service")
    def test_update_success(self, mock_get_reg, client):
        updated_dict = {**SAMPLE_TEMPLATE_DICT, "description": "Updated desc"}
        mock_reg = MagicMock()
        mock_reg.update_template.return_value = True
        mock_reg.get_template.return_value = updated_dict
        mock_get_reg.return_value = mock_reg

        resp = client.put("/api/v1/tool-chains/tmpl-1", json={"description": "Updated desc"})

        assert resp.status_code == 200
        assert resp.json()["description"] == "Updated desc"

    @patch("mcpgateway.tool_chains.registry.get_tool_chain_registry_service")
    def test_update_not_found(self, mock_get_reg, client):
        mock_reg = MagicMock()
        mock_reg.update_template.return_value = False
        mock_get_reg.return_value = mock_reg

        resp = client.put("/api/v1/tool-chains/nonexistent", json={"description": "x"})

        assert resp.status_code == 404


class TestDeleteTemplate:
    @patch("mcpgateway.tool_chains.registry.get_tool_chain_registry_service")
    def test_delete_success(self, mock_get_reg, client):
        mock_reg = MagicMock()
        mock_reg.delete_template.return_value = True
        mock_get_reg.return_value = mock_reg

        resp = client.delete("/api/v1/tool-chains/tmpl-1")

        assert resp.status_code == 204

    @patch("mcpgateway.tool_chains.registry.get_tool_chain_registry_service")
    def test_delete_not_found(self, mock_get_reg, client):
        mock_reg = MagicMock()
        mock_reg.delete_template.return_value = False
        mock_get_reg.return_value = mock_reg

        resp = client.delete("/api/v1/tool-chains/nonexistent")

        assert resp.status_code == 404


class TestExecuteTemplate:
    @patch("mcpgateway.tool_chains.executor.ChainExecutor")
    @patch("mcpgateway.tool_chains.compiler.ChainCompiler")
    @patch("mcpgateway.tool_chains.registry.get_tool_chain_registry_service")
    def test_execute_success(self, mock_get_reg, mock_compiler_cls, mock_executor_cls, client):
        mock_reg = MagicMock()
        mock_reg.get_template.return_value = SAMPLE_TEMPLATE_DICT
        mock_get_reg.return_value = mock_reg

        mock_compiled = MagicMock()
        mock_compiler = MagicMock()
        mock_compiler.compile.return_value = mock_compiled
        mock_compiler_cls.return_value = mock_compiler

        mock_result = MagicMock()
        mock_result.execution_id = "exec-1"
        mock_result.template_name = "test-chain"
        mock_result.correlation_id = "corr-1"
        mock_result.success = True
        mock_result.steps = []
        mock_result.output = {"result": "ok"}
        mock_result.total_execution_time_ms = 123.0
        mock_result.error = None
        mock_executor = MagicMock()
        mock_executor.execute = AsyncMock(return_value=mock_result)
        mock_executor_cls.return_value = mock_executor

        resp = client.post(
            "/api/v1/tool-chains/tmpl-1/execute",
            json={"parameter_values": {"key": "val"}, "correlation_id": "corr-1"},
        )

        assert resp.status_code == 200
        data = resp.json()
        assert data["execution_id"] == "exec-1"
        assert data["success"] is True
        assert data["output"] == {"result": "ok"}

    @patch("mcpgateway.tool_chains.registry.get_tool_chain_registry_service")
    def test_execute_template_not_found(self, mock_get_reg, client):
        mock_reg = MagicMock()
        mock_reg.get_template.return_value = None
        mock_get_reg.return_value = mock_reg

        resp = client.post("/api/v1/tool-chains/nonexistent/execute", json={})

        assert resp.status_code == 404


class TestForkTemplate:
    @patch("mcpgateway.tool_chains.registry.get_tool_chain_registry_service")
    def test_fork_success(self, mock_get_reg, client):
        forked = {**SAMPLE_TEMPLATE_DICT, "id": "fork-1", "name": "my-fork", "forked_from": "tmpl-1"}
        mock_reg = MagicMock()
        mock_reg.fork_template.return_value = "fork-1"
        mock_reg.get_template.return_value = forked
        mock_get_reg.return_value = mock_reg

        resp = client.post("/api/v1/tool-chains/tmpl-1/fork", json={"new_name": "my-fork"})

        assert resp.status_code == 201
        data = resp.json()
        assert data["id"] == "fork-1"
        assert data["forked_from"] == "tmpl-1"

    @patch("mcpgateway.tool_chains.registry.get_tool_chain_registry_service")
    def test_fork_source_not_found(self, mock_get_reg, client):
        mock_reg = MagicMock()
        mock_reg.fork_template.return_value = None
        mock_get_reg.return_value = mock_reg

        resp = client.post("/api/v1/tool-chains/nonexistent/fork", json={"new_name": "x"})

        assert resp.status_code == 404


class TestPublishTemplate:
    @patch("mcpgateway.tool_chains.registry.get_tool_chain_registry_service")
    def test_publish_success(self, mock_get_reg, client):
        published = {**SAMPLE_TEMPLATE_DICT, "visibility": "organization"}
        mock_reg = MagicMock()
        mock_reg.publish_template.return_value = True
        mock_reg.get_template.return_value = published
        mock_get_reg.return_value = mock_reg

        resp = client.post("/api/v1/tool-chains/tmpl-1/publish", json={"visibility": "organization"})

        assert resp.status_code == 200
        assert resp.json()["visibility"] == "organization"

    @patch("mcpgateway.tool_chains.registry.get_tool_chain_registry_service")
    def test_publish_invalid_visibility(self, mock_get_reg, client):
        mock_reg = MagicMock()
        mock_reg.publish_template.side_effect = ValueError("Invalid visibility 'bad'")
        mock_get_reg.return_value = mock_reg

        resp = client.post("/api/v1/tool-chains/tmpl-1/publish", json={"visibility": "bad"})

        assert resp.status_code == 400

    @patch("mcpgateway.tool_chains.registry.get_tool_chain_registry_service")
    def test_publish_not_found(self, mock_get_reg, client):
        mock_reg = MagicMock()
        mock_reg.publish_template.return_value = False
        mock_get_reg.return_value = mock_reg

        resp = client.post("/api/v1/tool-chains/nonexistent/publish", json={"visibility": "public"})

        assert resp.status_code == 404


class TestGetExecution:
    def test_get_execution_not_found(self, app, client):
        from mcpgateway.db import get_db

        mock_db = MagicMock()
        mock_db.query.return_value.filter.return_value.first.return_value = None
        app.dependency_overrides[get_db] = lambda: mock_db

        resp = client.get("/api/v1/tool-chains/executions/nonexistent")

        assert resp.status_code == 404
