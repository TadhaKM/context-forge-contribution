# -*- coding: utf-8 -*-
"""Unit tests for AnalyticsQueryService.

Copyright 2025
SPDX-License-Identifier: Apache-2.0
"""

from datetime import datetime, timedelta, timezone
from unittest.mock import MagicMock, patch

import pytest

from mcpgateway.services.analytics_query_service import (
    AnalyticsQueryService,
    get_analytics_query_service,
)


@pytest.fixture
def svc():
    return AnalyticsQueryService()


# ===================================
# A/B Testing: is_user_in_analytics_cohort
# ===================================


class TestABTestCohort:
    """Tests for deterministic hash-based A/B testing."""

    @patch("mcpgateway.services.analytics_query_service.settings")
    def test_disabled_returns_false(self, mock_settings, svc):
        mock_settings.analytics_ranking_enabled = False
        mock_settings.analytics_ranking_rollout_percentage = 100
        assert svc.is_user_in_analytics_cohort("user@example.com") is False

    @patch("mcpgateway.services.analytics_query_service.settings")
    def test_100_percent_rollout(self, mock_settings, svc):
        mock_settings.analytics_ranking_enabled = True
        mock_settings.analytics_ranking_rollout_percentage = 100
        assert svc.is_user_in_analytics_cohort("user@example.com") is True

    @patch("mcpgateway.services.analytics_query_service.settings")
    def test_0_percent_rollout(self, mock_settings, svc):
        mock_settings.analytics_ranking_enabled = True
        mock_settings.analytics_ranking_rollout_percentage = 0
        assert svc.is_user_in_analytics_cohort("user@example.com") is False

    @patch("mcpgateway.services.analytics_query_service.settings")
    def test_none_email_returns_false(self, mock_settings, svc):
        mock_settings.analytics_ranking_enabled = True
        mock_settings.analytics_ranking_rollout_percentage = 50
        assert svc.is_user_in_analytics_cohort(None) is False

    @patch("mcpgateway.services.analytics_query_service.settings")
    def test_deterministic_assignment(self, mock_settings, svc):
        """Same user always gets the same result."""
        mock_settings.analytics_ranking_enabled = True
        mock_settings.analytics_ranking_rollout_percentage = 50
        result1 = svc.is_user_in_analytics_cohort("stable@example.com")
        result2 = svc.is_user_in_analytics_cohort("stable@example.com")
        assert result1 == result2

    @patch("mcpgateway.services.analytics_query_service.settings")
    def test_different_users_different_buckets(self, mock_settings, svc):
        """With 50% rollout, different users may get different assignments."""
        mock_settings.analytics_ranking_enabled = True
        mock_settings.analytics_ranking_rollout_percentage = 50
        results = set()
        for i in range(100):
            results.add(svc.is_user_in_analytics_cohort(f"user{i}@example.com"))
        # With 100 users at 50%, we should see both True and False
        assert True in results
        assert False in results


# ===================================
# get_tool_metrics
# ===================================


class TestGetToolMetrics:
    """Tests for tool metrics retrieval."""

    @patch("mcpgateway.services.analytics_query_service.fresh_db_session")
    def test_returns_metrics_from_hourly(self, mock_session, svc):
        mock_db = MagicMock()
        mock_session.return_value.__enter__ = MagicMock(return_value=mock_db)
        mock_session.return_value.__exit__ = MagicMock(return_value=False)

        # Mock hourly rollup result
        hourly_row = MagicMock()
        hourly_row.total = 100
        hourly_row.success = 95
        hourly_row.failure = 5
        hourly_row.avg_rt = 0.05
        hourly_row.p50 = 0.03
        hourly_row.p95 = 0.08
        hourly_row.p99 = 0.15
        mock_db.execute.return_value.one_or_none.return_value = hourly_row

        # Mock usage event stats
        usage_row = MagicMock()
        usage_row.unique_users = 10
        usage_row.unique_sessions = 20

        # Second call for usage stats
        def execute_side_effect(stmt):
            result = MagicMock()
            if "unique_users" in str(stmt) or hasattr(stmt, '_label_resolve_dict'):
                result.one_or_none.return_value = usage_row
                result.one.return_value = usage_row
            else:
                result.one_or_none.return_value = hourly_row
                result.one.return_value = hourly_row
                result.scalar.return_value = 3
            return result

        mock_db.execute.side_effect = execute_side_effect

        metrics = svc.get_tool_metrics("tool-123", "7d")
        assert metrics["tool_id"] == "tool-123"
        assert metrics["period"] == "7d"

    @patch("mcpgateway.services.analytics_query_service.fresh_db_session")
    def test_falls_back_to_raw_metrics(self, mock_session, svc):
        mock_db = MagicMock()
        mock_session.return_value.__enter__ = MagicMock(return_value=mock_db)
        mock_session.return_value.__exit__ = MagicMock(return_value=False)

        # Hourly returns None (no data)
        empty_row = MagicMock()
        empty_row.total = None

        raw_row = MagicMock()
        raw_row.total = 50
        raw_row.success_sum = 48
        raw_row.avg_rt = 0.04

        usage_row = MagicMock()
        usage_row.unique_users = 5
        usage_row.unique_sessions = 10

        call_count = [0]

        def execute_side_effect(stmt):
            result = MagicMock()
            call_count[0] += 1
            if call_count[0] == 1:
                result.one_or_none.return_value = empty_row
            elif call_count[0] == 2:
                result.one.return_value = raw_row
            elif call_count[0] == 3:
                result.all.return_value = [MagicMock(**{"__getitem__": lambda s, i: 0.04})]
            else:
                result.one_or_none.return_value = usage_row
                result.one.return_value = usage_row
                result.scalar.return_value = 2
            return result

        mock_db.execute.side_effect = execute_side_effect

        metrics = svc.get_tool_metrics("tool-456", "24h")
        assert metrics["tool_id"] == "tool-456"
        assert metrics["period"] == "24h"


# ===================================
# get_tool_ranking
# ===================================


class TestGetToolRanking:
    """Tests for tool ranking retrieval."""

    @patch("mcpgateway.services.analytics_query_service.fresh_db_session")
    def test_returns_ranking(self, mock_session, svc):
        mock_db = MagicMock()
        mock_session.return_value.__enter__ = MagicMock(return_value=mock_db)
        mock_session.return_value.__exit__ = MagicMock(return_value=False)

        ranking = MagicMock()
        ranking.tool_id = "tool-1"
        ranking.composite_score = 0.82
        ranking.popularity_score = 0.9
        ranking.success_rate_score = 0.95
        ranking.latency_score = 0.7
        ranking.recency_score = 0.8
        ranking.trend_score = 0.6
        ranking.rating_score = 0.5
        ranking.popularity_weight = 0.25
        ranking.success_rate_weight = 0.20
        ranking.latency_weight = 0.15
        ranking.recency_weight = 0.15
        ranking.trend_weight = 0.15
        ranking.rating_weight = 0.10
        ranking.category = "data"
        ranking.computed_at = datetime(2026, 3, 20, 12, 0, 0, tzinfo=timezone.utc)

        call_count = [0]

        def execute_side_effect(stmt):
            result = MagicMock()
            call_count[0] += 1
            if call_count[0] == 1:
                result.scalar_one_or_none.return_value = ranking
            elif call_count[0] == 2:
                result.scalar.return_value = 2  # global rank
            else:
                result.scalar.return_value = 0  # category rank
            return result

        mock_db.execute.side_effect = execute_side_effect

        data = svc.get_tool_ranking("tool-1")
        assert data is not None
        assert data["tool_id"] == "tool-1"
        assert data["composite_score"] == 0.82
        assert data["global_rank"] == 3  # 2 tools scored higher + 1
        assert data["category_rank"] == 1
        assert "popularity" in data["component_scores"]

    @patch("mcpgateway.services.analytics_query_service.fresh_db_session")
    def test_returns_none_for_missing_tool(self, mock_session, svc):
        mock_db = MagicMock()
        mock_session.return_value.__enter__ = MagicMock(return_value=mock_db)
        mock_session.return_value.__exit__ = MagicMock(return_value=False)

        mock_db.execute.return_value.scalar_one_or_none.return_value = None

        data = svc.get_tool_ranking("nonexistent")
        assert data is None


# ===================================
# get_system_overview
# ===================================


class TestGetSystemOverview:
    """Tests for system overview retrieval."""

    @patch("mcpgateway.services.analytics_query_service.fresh_db_session")
    def test_returns_overview_from_hourly(self, mock_session, svc):
        mock_db = MagicMock()
        mock_session.return_value.__enter__ = MagicMock(return_value=mock_db)
        mock_session.return_value.__exit__ = MagicMock(return_value=False)

        agg_row = MagicMock()
        agg_row.total = 5000
        agg_row.success = 4900
        agg_row.failures = 100
        agg_row.active_tools = 42
        agg_row.p50 = 0.03
        agg_row.p95 = 0.09

        top_row = MagicMock()
        top_row.tool_id = "t1"
        top_row.tool_name = "Tool 1"
        top_row.count = 500

        call_count = [0]

        def execute_side_effect(stmt):
            result = MagicMock()
            call_count[0] += 1
            if call_count[0] == 1:
                result.one_or_none.return_value = agg_row
            elif call_count[0] == 2:
                result.all.return_value = [top_row]
            else:
                result.all.return_value = []
            return result

        mock_db.execute.side_effect = execute_side_effect

        # Patch trending service to avoid import issues
        with patch("mcpgateway.services.analytics_query_service.AnalyticsQueryService._trending_tools", return_value=[]):
            overview = svc.get_system_overview("7d")

        assert overview["period"] == "7d"
        assert overview["total_invocations"] == 5000

    @patch("mcpgateway.services.analytics_query_service.fresh_db_session")
    def test_falls_back_to_raw_when_no_hourly(self, mock_session, svc):
        mock_db = MagicMock()
        mock_session.return_value.__enter__ = MagicMock(return_value=mock_db)
        mock_session.return_value.__exit__ = MagicMock(return_value=False)

        # Hourly returns no data
        empty_row = MagicMock()
        empty_row.total = None

        raw_row = MagicMock()
        raw_row.total = 200
        raw_row.active_tools = 10
        raw_row.avg_rt = 0.05

        call_count = [0]

        def execute_side_effect(stmt):
            result = MagicMock()
            call_count[0] += 1
            if call_count[0] == 1:
                result.one_or_none.return_value = empty_row
            elif call_count[0] == 2:
                result.one.return_value = raw_row
            elif call_count[0] == 3:
                result.scalar.return_value = 10  # failures
            else:
                result.all.return_value = []
            return result

        mock_db.execute.side_effect = execute_side_effect

        with patch("mcpgateway.services.analytics_query_service.AnalyticsQueryService._trending_tools", return_value=[]):
            overview = svc.get_system_overview("24h")

        assert overview["period"] == "24h"


# ===================================
# get_ranking_scores_for_tools
# ===================================


class TestGetRankingScoresForTools:
    """Tests for batch ranking score retrieval."""

    @patch("mcpgateway.services.analytics_query_service.fresh_db_session")
    def test_returns_scores(self, mock_session, svc):
        mock_db = MagicMock()
        mock_session.return_value.__enter__ = MagicMock(return_value=mock_db)
        mock_session.return_value.__exit__ = MagicMock(return_value=False)

        row1 = MagicMock()
        row1.tool_id = "t1"
        row1.composite_score = 0.8
        row2 = MagicMock()
        row2.tool_id = "t2"
        row2.composite_score = 0.6

        mock_db.execute.return_value.all.return_value = [row1, row2]

        scores = svc.get_ranking_scores_for_tools(["t1", "t2", "t3"])
        assert scores["t1"] == 0.8
        assert scores["t2"] == 0.6
        assert "t3" not in scores

    def test_empty_list_returns_empty(self, svc):
        assert svc.get_ranking_scores_for_tools([]) == {}


# ===================================
# log_search_event
# ===================================


class TestLogSearchEvent:
    """Tests for search event logging."""

    @patch("mcpgateway.services.analytics_query_service.fresh_db_session")
    def test_logs_event(self, mock_session, svc):
        mock_db = MagicMock()
        mock_session.return_value.__enter__ = MagicMock(return_value=mock_db)
        mock_session.return_value.__exit__ = MagicMock(return_value=False)

        svc.log_search_event("test query", "user@test.com", "analytics", 5)
        mock_db.add.assert_called_once()

    @patch("mcpgateway.services.analytics_query_service.fresh_db_session")
    def test_handles_db_error_gracefully(self, mock_session, svc):
        mock_session.return_value.__enter__ = MagicMock(side_effect=Exception("db error"))
        mock_session.return_value.__exit__ = MagicMock(return_value=False)

        # Should not raise
        svc.log_search_event("test", None, "baseline", 0)


# ===================================
# Singleton
# ===================================


class TestSingleton:
    """Tests for singleton pattern."""

    def test_get_analytics_query_service_returns_same_instance(self):
        import mcpgateway.services.analytics_query_service as mod

        mod._analytics_query_service = None
        svc1 = get_analytics_query_service()
        svc2 = get_analytics_query_service()
        assert svc1 is svc2
        mod._analytics_query_service = None  # cleanup
