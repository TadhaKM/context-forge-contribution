# -*- coding: utf-8 -*-
"""Unit tests for analytics API endpoints (metrics, ranking, overview).

Copyright 2025
SPDX-License-Identifier: Apache-2.0
"""

from unittest.mock import MagicMock, patch

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient

from mcpgateway.routers.analytics_router import router


@pytest.fixture
def app():
    app = FastAPI()
    app.include_router(router)
    return app


@pytest.fixture
def client(app):
    return TestClient(app)


# Patch auth dependency globally for all endpoint tests
@pytest.fixture(autouse=True)
def mock_auth():
    with patch(
        "mcpgateway.routers.analytics_router.get_current_user_with_permissions",
        return_value={"email": "test@example.com", "role": "platform_admin", "teams": ["team1"]},
    ):
        yield


# ===================================
# GET /api/v1/analytics/tools/{id}/metrics
# ===================================


class TestToolMetricsEndpoint:
    """Tests for the tool metrics endpoint."""

    @patch("mcpgateway.services.analytics_query_service.get_analytics_query_service")
    def test_returns_metrics(self, mock_get_svc, client):
        mock_svc = MagicMock()
        mock_svc.get_tool_metrics.return_value = {
            "tool_id": "t1",
            "period": "7d",
            "total_invocations": 100,
            "unique_users": 10,
            "unique_sessions": 20,
            "success_rate": 0.95,
            "error_count": 5,
            "p50_latency_ms": 45.0,
            "p95_latency_ms": 120.5,
            "p99_latency_ms": 250.0,
            "repeat_rate": 0.4,
        }
        mock_get_svc.return_value = mock_svc

        resp = client.get("/api/v1/analytics/tools/t1/metrics?period=7d")
        assert resp.status_code == 200
        data = resp.json()
        assert data["tool_id"] == "t1"
        assert data["total_invocations"] == 100
        assert data["success_rate"] == 0.95
        assert data["p50_latency_ms"] == 45.0

    @patch("mcpgateway.services.analytics_query_service.get_analytics_query_service")
    def test_default_period(self, mock_get_svc, client):
        mock_svc = MagicMock()
        mock_svc.get_tool_metrics.return_value = {
            "tool_id": "t2",
            "period": "7d",
            "total_invocations": 0,
            "unique_users": 0,
            "unique_sessions": 0,
            "success_rate": 0.0,
            "error_count": 0,
            "p50_latency_ms": None,
            "p95_latency_ms": None,
            "p99_latency_ms": None,
            "repeat_rate": 0.0,
        }
        mock_get_svc.return_value = mock_svc

        resp = client.get("/api/v1/analytics/tools/t2/metrics")
        assert resp.status_code == 200
        assert resp.json()["period"] == "7d"

    @patch("mcpgateway.services.analytics_query_service.get_analytics_query_service")
    def test_24h_period(self, mock_get_svc, client):
        mock_svc = MagicMock()
        mock_svc.get_tool_metrics.return_value = {
            "tool_id": "t3",
            "period": "24h",
            "total_invocations": 50,
            "unique_users": 5,
            "unique_sessions": 8,
            "success_rate": 1.0,
            "error_count": 0,
            "p50_latency_ms": 20.0,
            "p95_latency_ms": 60.0,
            "p99_latency_ms": 100.0,
            "repeat_rate": 0.2,
        }
        mock_get_svc.return_value = mock_svc

        resp = client.get("/api/v1/analytics/tools/t3/metrics?period=24h")
        assert resp.status_code == 200
        assert resp.json()["period"] == "24h"

    @patch("mcpgateway.services.analytics_query_service.get_analytics_query_service")
    def test_500_on_service_error(self, mock_get_svc, client):
        mock_svc = MagicMock()
        mock_svc.get_tool_metrics.side_effect = Exception("DB error")
        mock_get_svc.return_value = mock_svc

        resp = client.get("/api/v1/analytics/tools/t1/metrics")
        assert resp.status_code == 500


# ===================================
# GET /api/v1/analytics/tools/{id}/ranking
# ===================================


class TestToolRankingEndpoint:
    """Tests for the tool ranking endpoint."""

    @patch("mcpgateway.services.analytics_query_service.get_analytics_query_service")
    def test_returns_ranking(self, mock_get_svc, client):
        mock_svc = MagicMock()
        mock_svc.get_tool_ranking.return_value = {
            "tool_id": "t1",
            "composite_score": 0.82,
            "global_rank": 3,
            "category_rank": 1,
            "category": "data",
            "component_scores": {
                "popularity": {"score": 0.9, "weight": 0.25, "weighted": 0.225},
                "success_rate": {"score": 0.95, "weight": 0.20, "weighted": 0.19},
                "latency": {"score": 0.7, "weight": 0.15, "weighted": 0.105},
                "recency": {"score": 0.8, "weight": 0.15, "weighted": 0.12},
                "trend": {"score": 0.6, "weight": 0.15, "weighted": 0.09},
                "rating": {"score": 0.5, "weight": 0.10, "weighted": 0.05},
            },
            "computed_at": "2026-03-20T12:00:00+00:00",
        }
        mock_get_svc.return_value = mock_svc

        resp = client.get("/api/v1/analytics/tools/t1/ranking")
        assert resp.status_code == 200
        data = resp.json()
        assert data["composite_score"] == 0.82
        assert data["global_rank"] == 3
        assert data["category_rank"] == 1
        assert "popularity" in data["component_scores"]
        assert data["component_scores"]["popularity"]["score"] == 0.9

    @patch("mcpgateway.services.analytics_query_service.get_analytics_query_service")
    def test_404_when_no_ranking(self, mock_get_svc, client):
        mock_svc = MagicMock()
        mock_svc.get_tool_ranking.return_value = None
        mock_get_svc.return_value = mock_svc

        resp = client.get("/api/v1/analytics/tools/nonexistent/ranking")
        assert resp.status_code == 404
        assert "No ranking data found" in resp.json()["detail"]

    @patch("mcpgateway.services.analytics_query_service.get_analytics_query_service")
    def test_500_on_service_error(self, mock_get_svc, client):
        mock_svc = MagicMock()
        mock_svc.get_tool_ranking.side_effect = Exception("DB error")
        mock_get_svc.return_value = mock_svc

        resp = client.get("/api/v1/analytics/tools/t1/ranking")
        assert resp.status_code == 500


# ===================================
# GET /api/v1/analytics/system/overview
# ===================================


class TestSystemOverviewEndpoint:
    """Tests for the system overview endpoint."""

    @patch("mcpgateway.services.analytics_query_service.get_analytics_query_service")
    def test_returns_overview(self, mock_get_svc, client):
        mock_svc = MagicMock()
        mock_svc.get_system_overview.return_value = {
            "period": "7d",
            "total_invocations": 5000,
            "total_errors": 50,
            "overall_success_rate": 0.99,
            "active_tools_count": 42,
            "avg_p50_latency_ms": 30.0,
            "avg_p95_latency_ms": 95.0,
            "top_tools": [
                {"tool_id": "t1", "tool_name": "Tool 1", "invocation_count": 500},
            ],
            "trending_tools": [
                {"tool_id": "t2", "tool_name": "Tool 2", "trending_score": 0.8, "growth_percentage": 120.0},
            ],
        }
        mock_get_svc.return_value = mock_svc

        resp = client.get("/api/v1/analytics/system/overview?period=7d")
        assert resp.status_code == 200
        data = resp.json()
        assert data["total_invocations"] == 5000
        assert data["overall_success_rate"] == 0.99
        assert len(data["top_tools"]) == 1
        assert len(data["trending_tools"]) == 1

    @patch("mcpgateway.services.analytics_query_service.get_analytics_query_service")
    def test_30d_period(self, mock_get_svc, client):
        mock_svc = MagicMock()
        mock_svc.get_system_overview.return_value = {
            "period": "30d",
            "total_invocations": 15000,
            "total_errors": 150,
            "overall_success_rate": 0.99,
            "active_tools_count": 55,
            "avg_p50_latency_ms": 25.0,
            "avg_p95_latency_ms": 80.0,
            "top_tools": [],
            "trending_tools": [],
        }
        mock_get_svc.return_value = mock_svc

        resp = client.get("/api/v1/analytics/system/overview?period=30d")
        assert resp.status_code == 200
        assert resp.json()["period"] == "30d"

    @patch("mcpgateway.services.analytics_query_service.get_analytics_query_service")
    def test_500_on_service_error(self, mock_get_svc, client):
        mock_svc = MagicMock()
        mock_svc.get_system_overview.side_effect = Exception("DB error")
        mock_get_svc.return_value = mock_svc

        resp = client.get("/api/v1/analytics/system/overview")
        assert resp.status_code == 500
