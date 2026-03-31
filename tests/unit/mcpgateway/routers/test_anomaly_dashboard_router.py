# -*- coding: utf-8 -*-
"""Unit tests for analytics router anomaly, dashboard, and issue reporting endpoints.

Copyright 2025
SPDX-License-Identifier: Apache-2.0
"""

from datetime import datetime, timezone
from unittest.mock import MagicMock, patch

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient

from mcpgateway.middleware.rbac import get_current_user_with_permissions
from mcpgateway.routers.analytics_router import router


def _fake_auth():
    return {"email": "test@example.com", "role": "platform_admin", "teams": ["team1"]}


@pytest.fixture
def app():
    test_app = FastAPI()
    test_app.include_router(router)
    test_app.dependency_overrides[get_current_user_with_permissions] = _fake_auth
    return test_app


@pytest.fixture
def client(app):
    return TestClient(app)


class TestDecliningToolsEndpoint:
    @patch("mcpgateway.db.fresh_db_session")
    def test_returns_empty_when_no_anomalies(self, mock_session_ctx, client):
        mock_db = MagicMock()
        mock_db.query.return_value.filter.return_value.order_by.return_value.all.return_value = []
        mock_session_ctx.return_value.__enter__ = MagicMock(return_value=mock_db)
        mock_session_ctx.return_value.__exit__ = MagicMock(return_value=False)

        resp = client.get("/api/v1/analytics/tools/declining")

        assert resp.status_code == 200
        data = resp.json()
        assert data["total_count"] == 0
        assert data["tools"] == []

    @patch("mcpgateway.db.fresh_db_session")
    def test_returns_grouped_anomalies(self, mock_session_ctx, client):
        now = datetime.now(timezone.utc)
        mock_anomaly = MagicMock()
        mock_anomaly.tool_id = "t1"
        mock_anomaly.anomaly_type = "usage_drop"
        mock_anomaly.severity = "high"
        mock_anomaly.description = "Usage dropped 50%"
        mock_anomaly.detected_at = now
        mock_anomaly.resolved_at = None

        mock_tool = MagicMock()
        mock_tool.id = "t1"
        mock_tool.name = "my-tool"

        mock_db = MagicMock()
        # First query: anomalies; second query: tools
        mock_db.query.return_value.filter.return_value.order_by.return_value.all.return_value = [mock_anomaly]
        mock_db.query.return_value.filter.return_value.all.return_value = [mock_tool]
        mock_session_ctx.return_value.__enter__ = MagicMock(return_value=mock_db)
        mock_session_ctx.return_value.__exit__ = MagicMock(return_value=False)

        resp = client.get("/api/v1/analytics/tools/declining")

        assert resp.status_code == 200
        data = resp.json()
        assert data["total_count"] == 1
        assert data["tools"][0]["tool_id"] == "t1"
        assert len(data["tools"][0]["anomalies"]) == 1


class TestDashboardEndpoint:
    @patch("mcpgateway.services.dashboard_service.get_dashboard_service")
    @patch("mcpgateway.db.fresh_db_session")
    def test_returns_dashboard(self, mock_session_ctx, mock_get_svc, client):
        mock_svc = MagicMock()
        mock_svc.build_dashboard.return_value = {
            "tool_id": "t1",
            "period": "7d",
            "generated_at": "2025-01-01T00:00:00+00:00",
            "overview": {"invocations": 100, "users": 10, "success_rate": 0.95, "avg_latency_ms": 50},
            "usage_timeline": [],
            "error_timeline": [],
            "latency_histogram": {"<100ms": 80, "100-500ms": 15, ">5s": 0},
            "top_users": [],
            "retention": {"1d": 0.5, "7d": 0.3, "30d": 0.1},
            "category_benchmarks": None,
            "quality_signals": {"error_trend": "stable"},
            "anomalies": [],
            "suggestions": [],
        }
        mock_get_svc.return_value = mock_svc

        mock_db = MagicMock()
        mock_session_ctx.return_value.__enter__ = MagicMock(return_value=mock_db)
        mock_session_ctx.return_value.__exit__ = MagicMock(return_value=False)

        resp = client.get("/api/v1/analytics/tools/t1/dashboard?period=7d")

        assert resp.status_code == 200
        data = resp.json()
        assert data["tool_id"] == "t1"
        assert data["overview"]["invocations"] == 100
        assert "retention" in data

    @patch("mcpgateway.routers.analytics_router.settings")
    def test_dashboard_disabled(self, mock_settings, client):
        mock_settings.dashboard_enabled = False

        resp = client.get("/api/v1/analytics/tools/t1/dashboard")

        assert resp.status_code == 403


class TestIssueReportingEndpoint:
    @patch("mcpgateway.db.fresh_db_session")
    @patch("mcpgateway.routers.analytics_router.settings")
    def test_create_issue_report(self, mock_settings, mock_session_ctx, client):
        mock_settings.issue_reporting_enabled = True
        mock_settings.alerting_enabled = False

        now = datetime.now(timezone.utc)
        mock_issue = MagicMock()
        mock_issue.id = "issue-1"
        mock_issue.tool_id = "t1"
        mock_issue.reporter_id = "test@example.com"
        mock_issue.issue_type = "error"
        mock_issue.description = "Tool crashes with input X"
        mock_issue.severity = "high"
        mock_issue.status = "open"
        mock_issue.created_at = now

        mock_db = MagicMock()
        mock_session_ctx.return_value.__enter__ = MagicMock(return_value=mock_db)
        mock_session_ctx.return_value.__exit__ = MagicMock(return_value=False)

        with patch("mcpgateway.db.ToolIssue", return_value=mock_issue):
            resp = client.post(
                "/api/v1/analytics/tools/t1/report",
                json={
                    "issue_type": "error",
                    "description": "Tool crashes with input X",
                    "severity": "high",
                },
            )

        assert resp.status_code == 201
        data = resp.json()
        assert data["id"] == "issue-1"
        assert data["issue_type"] == "error"
        assert data["status"] == "open"

    @patch("mcpgateway.routers.analytics_router.settings")
    def test_issue_reporting_disabled(self, mock_settings, client):
        mock_settings.issue_reporting_enabled = False

        resp = client.post(
            "/api/v1/analytics/tools/t1/report",
            json={"issue_type": "error", "description": "test", "severity": "low"},
        )

        assert resp.status_code == 403

    @patch("mcpgateway.routers.analytics_router.settings")
    def test_invalid_issue_type(self, mock_settings, client):
        mock_settings.issue_reporting_enabled = True

        resp = client.post(
            "/api/v1/analytics/tools/t1/report",
            json={"issue_type": "invalid", "description": "test", "severity": "low"},
        )

        assert resp.status_code == 400

    @patch("mcpgateway.routers.analytics_router.settings")
    def test_invalid_severity(self, mock_settings, client):
        mock_settings.issue_reporting_enabled = True

        resp = client.post(
            "/api/v1/analytics/tools/t1/report",
            json={"issue_type": "error", "description": "test", "severity": "critical"},
        )

        assert resp.status_code == 400


class TestListIssuesEndpoint:
    @patch("mcpgateway.db.fresh_db_session")
    def test_list_issues(self, mock_session_ctx, client):
        now = datetime.now(timezone.utc)
        mock_issue = MagicMock()
        mock_issue.id = "issue-1"
        mock_issue.tool_id = "t1"
        mock_issue.reporter_id = "user@test.com"
        mock_issue.issue_type = "performance"
        mock_issue.description = "Slow response"
        mock_issue.severity = "medium"
        mock_issue.status = "open"
        mock_issue.created_at = now

        mock_db = MagicMock()
        query_chain = mock_db.query.return_value.filter.return_value
        query_chain.count.return_value = 1
        query_chain.order_by.return_value.offset.return_value.limit.return_value.all.return_value = [mock_issue]
        mock_session_ctx.return_value.__enter__ = MagicMock(return_value=mock_db)
        mock_session_ctx.return_value.__exit__ = MagicMock(return_value=False)

        resp = client.get("/api/v1/analytics/tools/t1/issues")

        assert resp.status_code == 200
        data = resp.json()
        assert data["total_count"] == 1
        assert data["issues"][0]["issue_type"] == "performance"
