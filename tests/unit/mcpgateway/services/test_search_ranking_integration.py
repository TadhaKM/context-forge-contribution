# -*- coding: utf-8 -*-
"""Unit tests for analytics ranking integration in SemanticSearchService.

Copyright 2025
SPDX-License-Identifier: Apache-2.0
"""

from unittest.mock import AsyncMock, MagicMock, patch

import pytest

from mcpgateway.schemas import ToolSearchResult
from mcpgateway.services.semantic_search_service import SemanticSearchService

# The analytics service is lazily imported inside search_tools(), so we must
# patch at the source module path.
ANALYTICS_SVC_PATH = "mcpgateway.services.analytics_query_service.get_analytics_query_service"


@pytest.fixture
def search_service():
    svc = SemanticSearchService()
    svc.embedding_service = MagicMock()
    svc.embedding_service.embed_query = AsyncMock(return_value=[0.1] * 768)
    svc.vector_search_service = MagicMock()
    svc.vector_search_service.search_similar_tools = AsyncMock(return_value=[
        ToolSearchResult(tool_name="low_analytics_tool", similarity_score=0.9, description="A tool"),
        ToolSearchResult(tool_name="high_analytics_tool", similarity_score=0.7, description="B tool"),
    ])
    return svc


# ===================================
# Analytics Ranking Integration
# ===================================


class TestAnalyticsRankingIntegration:
    """Tests for analytics-boosted search ranking."""

    @pytest.mark.asyncio
    async def test_baseline_ranking_when_disabled(self, search_service):
        """When analytics is disabled, results keep original order."""
        mock_svc = MagicMock()
        mock_svc.is_user_in_analytics_cohort.return_value = False
        mock_svc.log_search_event = MagicMock()

        with patch(ANALYTICS_SVC_PATH, return_value=mock_svc):
            results = await search_service.search_tools("test query", user_email="user@test.com")

        assert len(results) == 2
        # Original order preserved (0.9 first)
        assert results[0].tool_name == "low_analytics_tool"

    @pytest.mark.asyncio
    async def test_analytics_ranking_reorders_results(self, search_service):
        """When analytics is enabled, results are re-ranked by blended score."""
        mock_svc = MagicMock()
        mock_svc.is_user_in_analytics_cohort.return_value = True
        mock_svc.get_ranking_scores_for_tools.return_value = {
            "low_analytics_tool": 0.1,
            "high_analytics_tool": 0.95,
        }
        mock_svc.log_search_event = MagicMock()

        with patch(ANALYTICS_SVC_PATH, return_value=mock_svc):
            with patch("mcpgateway.config.settings") as mock_settings:
                mock_settings.analytics_ranking_weight = 0.5
                results = await search_service.search_tools("test query", user_email="user@test.com")

        assert len(results) == 2
        # high_analytics_tool: 0.5*0.7 + 0.5*0.95 = 0.825
        # low_analytics_tool: 0.5*0.9 + 0.5*0.1 = 0.5
        assert results[0].tool_name == "high_analytics_tool"

    @pytest.mark.asyncio
    async def test_search_event_logged_with_analytics_method(self, search_service):
        """Search event is logged with 'analytics' ranking method."""
        mock_svc = MagicMock()
        mock_svc.is_user_in_analytics_cohort.return_value = True
        mock_svc.get_ranking_scores_for_tools.return_value = {}
        mock_svc.log_search_event = MagicMock()

        with patch(ANALYTICS_SVC_PATH, return_value=mock_svc):
            await search_service.search_tools("test", user_email="user@test.com")

        mock_svc.log_search_event.assert_called()
        call_kwargs = mock_svc.log_search_event.call_args
        # Check ranking_method is analytics (positional or keyword)
        assert "analytics" in str(call_kwargs)

    @pytest.mark.asyncio
    async def test_search_event_logged_with_baseline_method(self, search_service):
        """Search event is logged with 'baseline' when not in cohort."""
        mock_svc = MagicMock()
        mock_svc.is_user_in_analytics_cohort.return_value = False
        mock_svc.log_search_event = MagicMock()

        with patch(ANALYTICS_SVC_PATH, return_value=mock_svc):
            await search_service.search_tools("test", user_email="user@test.com")

        mock_svc.log_search_event.assert_called()
        call_kwargs = mock_svc.log_search_event.call_args
        assert "baseline" in str(call_kwargs)

    @pytest.mark.asyncio
    async def test_graceful_fallback_on_analytics_error(self, search_service):
        """If analytics service errors, results fall through to baseline."""
        mock_svc = MagicMock()
        mock_svc.is_user_in_analytics_cohort.side_effect = Exception("service down")
        mock_svc.log_search_event = MagicMock()

        with patch(ANALYTICS_SVC_PATH, return_value=mock_svc):
            results = await search_service.search_tools("test", user_email="user@test.com")

        assert len(results) == 2
        # Original order preserved
        assert results[0].tool_name == "low_analytics_tool"

    @pytest.mark.asyncio
    async def test_no_user_email_uses_baseline(self, search_service):
        """Without user_email, A/B assignment defaults to baseline."""
        mock_svc = MagicMock()
        mock_svc.is_user_in_analytics_cohort.return_value = False
        mock_svc.log_search_event = MagicMock()

        with patch(ANALYTICS_SVC_PATH, return_value=mock_svc):
            results = await search_service.search_tools("test")

        assert len(results) == 2

    @pytest.mark.asyncio
    async def test_weight_0_means_text_only(self, search_service):
        """With analytics_ranking_weight=0, scores are pure text relevance."""
        mock_svc = MagicMock()
        mock_svc.is_user_in_analytics_cohort.return_value = True
        mock_svc.get_ranking_scores_for_tools.return_value = {
            "low_analytics_tool": 0.0,
            "high_analytics_tool": 1.0,
        }
        mock_svc.log_search_event = MagicMock()

        with patch(ANALYTICS_SVC_PATH, return_value=mock_svc):
            with patch("mcpgateway.config.settings") as mock_settings:
                mock_settings.analytics_ranking_weight = 0.0
                results = await search_service.search_tools("test", user_email="user@test.com")

        # With weight=0, original text scores preserved
        assert results[0].tool_name == "low_analytics_tool"
        assert results[0].similarity_score == 0.9

    @pytest.mark.asyncio
    async def test_weight_1_means_analytics_only(self, search_service):
        """With analytics_ranking_weight=1.0, scores are pure analytics."""
        mock_svc = MagicMock()
        mock_svc.is_user_in_analytics_cohort.return_value = True
        mock_svc.get_ranking_scores_for_tools.return_value = {
            "low_analytics_tool": 0.1,
            "high_analytics_tool": 0.95,
        }
        mock_svc.log_search_event = MagicMock()

        with patch(ANALYTICS_SVC_PATH, return_value=mock_svc):
            with patch("mcpgateway.config.settings") as mock_settings:
                mock_settings.analytics_ranking_weight = 1.0
                results = await search_service.search_tools("test", user_email="user@test.com")

        assert results[0].tool_name == "high_analytics_tool"
        assert results[0].similarity_score == 0.95


# ===================================
# _apply_analytics_ranking method
# ===================================


class TestApplyAnalyticsRanking:
    """Tests for the _apply_analytics_ranking helper method."""

    def test_reorders_results_by_blended_score(self, search_service):
        results = [
            ToolSearchResult(tool_name="a", similarity_score=0.9),
            ToolSearchResult(tool_name="b", similarity_score=0.5),
        ]
        mock_svc = MagicMock()
        mock_svc.get_ranking_scores_for_tools.return_value = {"a": 0.1, "b": 0.95}

        with patch("mcpgateway.config.settings") as mock_settings:
            mock_settings.analytics_ranking_weight = 0.5
            reranked = search_service._apply_analytics_ranking(results, mock_svc)

        assert reranked[0].tool_name == "b"
        # b: 0.5*0.5 + 0.5*0.95 = 0.725
        # a: 0.5*0.9 + 0.5*0.1 = 0.5
        assert reranked[0].similarity_score > reranked[1].similarity_score

    def test_missing_ranking_defaults_to_zero(self, search_service):
        results = [
            ToolSearchResult(tool_name="a", similarity_score=0.8),
            ToolSearchResult(tool_name="b", similarity_score=0.6),
        ]
        mock_svc = MagicMock()
        mock_svc.get_ranking_scores_for_tools.return_value = {}

        with patch("mcpgateway.config.settings") as mock_settings:
            mock_settings.analytics_ranking_weight = 0.5
            reranked = search_service._apply_analytics_ranking(results, mock_svc)

        # With no analytics scores (all 0), blended = 0.5*text + 0.5*0
        assert reranked[0].tool_name == "a"  # higher text score wins

    def test_empty_results_unchanged(self, search_service):
        mock_svc = MagicMock()
        mock_svc.get_ranking_scores_for_tools.return_value = {}

        with patch("mcpgateway.config.settings") as mock_settings:
            mock_settings.analytics_ranking_weight = 0.5
            reranked = search_service._apply_analytics_ranking([], mock_svc)

        assert reranked == []
