# -*- coding: utf-8 -*-
"""Unit tests for search_ranking_scorer.

Tests cover:
- Pure component score functions
- Composite score computation and weight validation
- Zero-invocation edge cases
- recompute_all_tools with mocked DB
- Background task lifecycle

Copyright 2025
SPDX-License-Identifier: Apache-2.0
"""

import asyncio
import math
from contextlib import contextmanager
from unittest.mock import AsyncMock, MagicMock, patch

import pytest

from mcpgateway.services.search_ranking_scorer import (
    SearchRankingScorer,
    _DEFAULT_WEIGHTS,
    _latency_score,
    _popularity_score,
    _recency_score,
    _success_rate_score,
    _trend_score,
    get_search_ranking_scorer,
)


# ---------------------------------------------------------------------------
# Pure component score function tests
# ---------------------------------------------------------------------------


class TestPopularityScore:
    def test_zero_invocations(self):
        assert _popularity_score(0) == 0.0

    def test_one_invocation(self):
        score = _popularity_score(1)
        assert score == pytest.approx(math.log10(2) / 5.0, rel=1e-6)
        assert 0.0 < score < 1.0

    def test_high_volume_capped_at_one(self):
        # log10(1 + 10^5) / 5 == 1.0 exactly at 99999 invocations
        assert _popularity_score(100_000) == 1.0

    def test_log_scale_growth(self):
        s10 = _popularity_score(10)
        s100 = _popularity_score(100)
        s1000 = _popularity_score(1000)
        # Monotonically increasing with diminishing returns
        assert s100 > s10
        assert s1000 > s100
        # Growth slows down (diminishing returns from log scale)
        assert (s1000 - s100) < (s100 - s10) * 2


class TestSuccessRateScore:
    def test_zero_success(self):
        assert _success_rate_score(0.0) == 0.0

    def test_full_success(self):
        assert _success_rate_score(1.0) == 1.0

    def test_midpoint(self):
        assert _success_rate_score(0.5) == 0.5

    def test_clamps_above_one(self):
        assert _success_rate_score(1.5) == 1.0

    def test_clamps_below_zero(self):
        assert _success_rate_score(-0.1) == 0.0


class TestLatencyScore:
    def test_none_returns_neutral(self):
        assert _latency_score(None) == 0.5

    def test_zero_latency_is_perfect(self):
        assert _latency_score(0.0) == 1.0

    def test_ceiling_latency_is_zero(self):
        assert _latency_score(5000.0) == 0.0

    def test_halfway_latency(self):
        assert _latency_score(2500.0) == pytest.approx(0.5, rel=1e-6)

    def test_over_ceiling_clamps_to_zero(self):
        assert _latency_score(10_000.0) == 0.0

    def test_inverse_relationship(self):
        assert _latency_score(100.0) > _latency_score(1000.0)


class TestRecencyScore:
    def test_none_returns_zero(self):
        assert _recency_score(None) == 0.0

    def test_zero_days_is_one(self):
        assert _recency_score(0.0) == pytest.approx(1.0, rel=1e-6)

    def test_thirty_days_is_approximately_point_37(self):
        score = _recency_score(30.0)
        assert score == pytest.approx(math.exp(-1.0), rel=1e-6)

    def test_sixty_days_lower_than_thirty(self):
        assert _recency_score(60.0) < _recency_score(30.0)

    def test_decay_is_exponential(self):
        s0 = _recency_score(0)
        s30 = _recency_score(30)
        s60 = _recency_score(60)
        # Exponential: ratio should be constant
        assert (s30 / s0) == pytest.approx(s60 / s30, rel=1e-4)


class TestTrendScore:
    def test_no_30d_no_7d_returns_zero(self):
        assert _trend_score(0, 0) == 0.0

    def test_no_30d_but_has_7d_returns_half(self):
        assert _trend_score(5, 0) == 0.5

    def test_on_trend_returns_one(self):
        # expected = 30 * 7/30 = 7; count_7d = 7 → ratio = 1.0
        assert _trend_score(7, 30) == pytest.approx(1.0, rel=1e-6)

    def test_below_trend(self):
        # expected = 30 * 7/30 = 7; count_7d = 3 → ratio < 1
        score = _trend_score(3, 30)
        assert 0.0 < score < 1.0

    def test_above_trend_capped_at_one(self):
        # Much higher 7d than expected
        assert _trend_score(100, 30) == 1.0


# ---------------------------------------------------------------------------
# Composite score and weight tests
# ---------------------------------------------------------------------------


class TestDefaultWeights:
    def test_weights_sum_to_one(self):
        total = sum(_DEFAULT_WEIGHTS.values())
        assert total == pytest.approx(1.0, abs=1e-9)

    def test_all_weights_positive(self):
        for k, v in _DEFAULT_WEIGHTS.items():
            assert v > 0, f"Weight {k} must be positive"

    def test_all_six_components_present(self):
        expected = {"popularity", "success_rate", "latency", "recency", "trend", "rating"}
        assert set(_DEFAULT_WEIGHTS.keys()) == expected


# ---------------------------------------------------------------------------
# SearchRankingScorer integration-style tests (with mocked dependencies)
# ---------------------------------------------------------------------------


def _make_mock_scorer(analytics_metrics=None, quality_signals=None, tool_ids=None):
    """Helper: build a SearchRankingScorer with fully mocked deps."""
    scorer = SearchRankingScorer.__new__(SearchRankingScorer)
    scorer._weights = dict(_DEFAULT_WEIGHTS)
    scorer._is_postgresql = False

    # Mock analytics service
    analytics_mock = MagicMock()
    if analytics_metrics is None:
        analytics_metrics = {
            "total_invocations": 0,
            "success_rate": 0.5,
            "p95_latency_ms": None,
        }
    analytics_mock.get_tool_metrics.return_value = analytics_metrics
    scorer._analytics = analytics_mock

    # Mock quality signals service
    quality_mock = MagicMock()
    if quality_signals is None:
        quality_signals = {"days_since_last_invocation": None}
    quality_mock.compute_quality_signals.return_value = quality_signals
    scorer._quality = quality_mock

    return scorer


class TestComputeRankingScore:
    def test_zero_invocations_produces_valid_score(self):
        scorer = _make_mock_scorer()
        with patch.object(scorer, "_upsert_score"):
            result = scorer.compute_ranking_score("tool-uuid-1")

        assert 0.0 <= result["composite_score"] <= 1.0
        assert result["tool_id"] == "tool-uuid-1"
        assert "popularity_score" in result
        assert "success_rate_score" in result
        assert "latency_score" in result
        assert "recency_score" in result
        assert "trend_score" in result
        assert "rating_score" in result

    def test_high_quality_tool_scores_above_half(self):
        scorer = _make_mock_scorer(
            analytics_metrics={
                "total_invocations": 1000,
                "success_rate": 0.99,
                "p95_latency_ms": 50.0,
            },
            quality_signals={"days_since_last_invocation": 0.0},
        )
        with patch.object(scorer, "_upsert_score"):
            result = scorer.compute_ranking_score("tool-uuid-2")

        assert result["composite_score"] > 0.5

    def test_never_invoked_tool_has_low_score(self):
        scorer = _make_mock_scorer(
            analytics_metrics={
                "total_invocations": 0,
                "success_rate": 0.5,
                "p95_latency_ms": None,
            },
            quality_signals={"days_since_last_invocation": None},
        )
        with patch.object(scorer, "_upsert_score"):
            result = scorer.compute_ranking_score("tool-uuid-3")

        # With 0 popularity, 0 recency, 0 trend, only success(0.5*0.2) + latency(0.5*0.15) + rating(0.5*0.1) = 0.175
        assert result["composite_score"] < 0.3

    def test_composite_matches_manual_calculation(self):
        total_invocations = 100
        success_rate = 0.8
        p95_ms = 1000.0
        days_inactive = 10.0

        analytics_30d = {"total_invocations": total_invocations, "success_rate": success_rate, "p95_latency_ms": p95_ms}
        analytics_7d = {"total_invocations": 20, "success_rate": success_rate, "p95_latency_ms": p95_ms}

        scorer = SearchRankingScorer.__new__(SearchRankingScorer)
        scorer._weights = dict(_DEFAULT_WEIGHTS)
        scorer._is_postgresql = False
        analytics_mock = MagicMock()
        analytics_mock.get_tool_metrics.side_effect = lambda tid, window: analytics_30d if window == "30d" else analytics_7d
        scorer._analytics = analytics_mock
        quality_mock = MagicMock()
        quality_mock.compute_quality_signals.return_value = {"days_since_last_invocation": days_inactive}
        scorer._quality = quality_mock

        with patch.object(scorer, "_upsert_score"):
            result = scorer.compute_ranking_score("tool-uuid-4")

        pop = min(1.0, math.log10(1 + total_invocations) / 5.0)
        suc = success_rate
        lat = max(0.0, 1.0 - p95_ms / 5000.0)
        rec = math.exp(-days_inactive / 30.0)
        expected_7d = total_invocations * 7.0 / 30.0
        trd = min(1.0, 20 / expected_7d)
        rat = 0.5

        w = _DEFAULT_WEIGHTS
        expected = w["popularity"] * pop + w["success_rate"] * suc + w["latency"] * lat + w["recency"] * rec + w["trend"] * trd + w["rating"] * rat
        expected = round(min(1.0, max(0.0, expected)), 6)

        assert result["composite_score"] == pytest.approx(expected, rel=1e-5)

    def test_upsert_called_once(self):
        scorer = _make_mock_scorer()
        with patch.object(scorer, "_upsert_score") as mock_upsert:
            scorer.compute_ranking_score("tool-uuid-5")
        mock_upsert.assert_called_once()

    def test_quality_signals_failure_uses_defaults(self):
        scorer = _make_mock_scorer()
        scorer._quality.compute_quality_signals.side_effect = Exception("DB error")
        with patch.object(scorer, "_upsert_score"):
            result = scorer.compute_ranking_score("tool-uuid-6")
        # recency_score should be 0.0 (None days → never invoked)
        assert result["recency_score"] == 0.0
        assert 0.0 <= result["composite_score"] <= 1.0


class TestRecomputeAllTools:
    def test_scores_all_enabled_tools(self):
        scorer = _make_mock_scorer()
        tool_ids = ["tool-1", "tool-2", "tool-3"]

        with patch.object(scorer, "_list_enabled_tool_ids", return_value=tool_ids):
            with patch.object(scorer, "compute_ranking_score", return_value={"composite_score": 0.5}) as mock_compute:
                count = scorer.recompute_all_tools()

        assert count == 3
        assert mock_compute.call_count == 3

    def test_skips_failed_tools_and_continues(self):
        scorer = _make_mock_scorer()
        tool_ids = ["tool-ok", "tool-fail", "tool-ok2"]

        def _compute(tool_id):
            if tool_id == "tool-fail":
                raise RuntimeError("score failed")
            return {"composite_score": 0.5}

        with patch.object(scorer, "_list_enabled_tool_ids", return_value=tool_ids):
            with patch.object(scorer, "compute_ranking_score", side_effect=_compute):
                count = scorer.recompute_all_tools()

        assert count == 2

    def test_empty_tool_list(self):
        scorer = _make_mock_scorer()
        with patch.object(scorer, "_list_enabled_tool_ids", return_value=[]):
            count = scorer.recompute_all_tools()
        assert count == 0


# ---------------------------------------------------------------------------
# Singleton
# ---------------------------------------------------------------------------


class TestSingleton:
    def test_get_search_ranking_scorer_returns_same_instance(self):
        import mcpgateway.services.search_ranking_scorer as module

        module._scorer = None  # reset
        s1 = get_search_ranking_scorer()
        s2 = get_search_ranking_scorer()
        assert s1 is s2
        module._scorer = None  # cleanup


# ---------------------------------------------------------------------------
# Background task
# ---------------------------------------------------------------------------


class TestBackgroundTask:
    @pytest.mark.asyncio
    async def test_start_creates_task(self):
        import mcpgateway.services.search_ranking_scorer as module

        module._ranking_task = None

        scorer_mock = MagicMock()
        scorer_mock.recompute_all_tools.return_value = 0

        with patch("mcpgateway.services.search_ranking_scorer.get_search_ranking_scorer", return_value=scorer_mock):
            from mcpgateway.services.search_ranking_scorer import start_ranking_background_task

            task = await start_ranking_background_task(interval_minutes=999)  # large interval to avoid looping

        assert task is not None
        assert not task.done()
        task.cancel()
        try:
            await task
        except asyncio.CancelledError:
            pass
        module._ranking_task = None

    @pytest.mark.asyncio
    async def test_stop_cancels_task(self):
        import mcpgateway.services.search_ranking_scorer as module

        scorer_mock = MagicMock()
        scorer_mock.recompute_all_tools.return_value = 0

        with patch("mcpgateway.services.search_ranking_scorer.get_search_ranking_scorer", return_value=scorer_mock):
            from mcpgateway.services.search_ranking_scorer import start_ranking_background_task, stop_ranking_background_task

            await start_ranking_background_task(interval_minutes=999)
            await stop_ranking_background_task()

        assert module._ranking_task is None

    @pytest.mark.asyncio
    async def test_stop_when_no_task_is_noop(self):
        import mcpgateway.services.search_ranking_scorer as module

        module._ranking_task = None
        from mcpgateway.services.search_ranking_scorer import stop_ranking_background_task

        # Should not raise
        await stop_ranking_background_task()
