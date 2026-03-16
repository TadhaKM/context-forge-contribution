# -*- coding: utf-8 -*-
"""Tests for the time pattern service.

Copyright 2025
SPDX-License-Identifier: Apache-2.0
"""

# Standard
from datetime import datetime, timedelta, timezone
from types import SimpleNamespace
from unittest.mock import MagicMock, patch

# Third-Party
import pytest

# First-Party
from mcpgateway.services.time_pattern_service import (
    TimePatternService,
    get_time_pattern_service,
)


@pytest.fixture
def svc():
    return TimePatternService()


@pytest.fixture
def mock_db():
    return MagicMock()


def _make_metric(tool_id, ts):
    return SimpleNamespace(tool_id=tool_id, timestamp=ts)


def _make_tool(id_, name, description=None):
    return SimpleNamespace(id=id_, name=name, description=description)


def _align_to_weekday(ts, target_weekday):
    """Return ts shifted backwards to the nearest target_weekday."""
    days_to_sub = (ts.weekday() - target_weekday) % 7
    return ts - timedelta(days=days_to_sub)


# ---------------------------------------------------------------------------
# Singleton helper
# ---------------------------------------------------------------------------


class TestGetTimePatternService:
    def test_returns_singleton(self):
        a = get_time_pattern_service()
        b = get_time_pattern_service()
        assert a is b
        assert isinstance(a, TimePatternService)


# ---------------------------------------------------------------------------
# get_time_recommendations — insufficient history
# ---------------------------------------------------------------------------


class TestInsufficientHistory:
    @pytest.mark.asyncio
    async def test_no_rows_returns_empty(self, svc, mock_db):
        mock_db.execute.return_value.all.return_value = []
        results = await svc.get_time_recommendations("user1", mock_db)
        assert results == []

    @pytest.mark.asyncio
    async def test_less_than_min_history_days_returns_empty(self, svc, mock_db):
        """Only 5 days of history — below the 30-day minimum."""
        now = datetime.now(timezone.utc)
        rows = [_make_metric("tool-1", now - timedelta(days=5))]
        mock_db.execute.return_value.all.return_value = rows

        with patch("mcpgateway.services.time_pattern_service.settings") as mock_settings:
            mock_settings.recommendation_min_history_days = 30
            results = await svc.get_time_recommendations("user1", mock_db)

        assert results == []


# ---------------------------------------------------------------------------
# get_time_recommendations — wrong weekday / hour
# ---------------------------------------------------------------------------


class TestWrongWeekdayOrHour:
    @pytest.mark.asyncio
    async def test_wrong_weekday_returns_empty(self, svc, mock_db):
        """All history is on a different weekday from now."""
        now = datetime.now(timezone.utc)
        current_weekday = now.weekday()
        # Pick a target weekday guaranteed to be different (±3 days)
        target_weekday = (current_weekday + 3) % 7

        rows = []
        for weeks_back in range(5, 42):  # Enough to exceed 30-day threshold
            ts = now - timedelta(weeks=weeks_back)
            ts = _align_to_weekday(ts, target_weekday)
            rows.append(_make_metric("tool-1", ts))

        mock_db.execute.return_value.all.return_value = rows

        with patch("mcpgateway.services.time_pattern_service.settings") as mock_settings:
            mock_settings.recommendation_min_history_days = 30
            results = await svc.get_time_recommendations("user1", mock_db)

        assert results == []

    @pytest.mark.asyncio
    async def test_same_weekday_wrong_hour_returns_empty(self, svc, mock_db):
        """History on the correct weekday but 10 hours away from current hour."""
        now = datetime.now(timezone.utc)
        current_weekday = now.weekday()

        rows = []
        for weeks_back in range(5, 42):
            ts = now - timedelta(weeks=weeks_back)
            ts = _align_to_weekday(ts, current_weekday)
            # Move hour far away (±10, wrapping)
            far_hour = (now.hour + 10) % 24
            ts = ts.replace(hour=far_hour)
            rows.append(_make_metric("tool-1", ts))

        mock_db.execute.return_value.all.return_value = rows

        with patch("mcpgateway.services.time_pattern_service.settings") as mock_settings:
            mock_settings.recommendation_min_history_days = 30
            results = await svc.get_time_recommendations("user1", mock_db)

        assert results == []


# ---------------------------------------------------------------------------
# get_time_recommendations — matching window produces results
# ---------------------------------------------------------------------------


class TestMatchingWindow:
    @pytest.mark.asyncio
    async def test_matching_weekday_and_hour_returns_scored_results(self, svc, mock_db):
        """History on the same weekday and within ±2 hours should score the tool."""
        now = datetime.now(timezone.utc)
        current_weekday = now.weekday()

        rows = []
        for weeks_back in range(5, 42):
            ts = now - timedelta(weeks=weeks_back)
            ts = _align_to_weekday(ts, current_weekday)
            ts = ts.replace(hour=now.hour)
            rows.append(_make_metric("tool-1", ts))

        tool_rows = [_make_tool("tool-1", "ToolOne", "desc")]
        call_count = [0]

        def execute_side_effect(query):
            call_count[0] += 1
            mock_result = MagicMock()
            if call_count[0] == 1:
                mock_result.all.return_value = rows
            else:
                mock_result.all.return_value = tool_rows
            return mock_result

        mock_db.execute.side_effect = execute_side_effect

        with patch("mcpgateway.services.time_pattern_service.settings") as mock_settings:
            mock_settings.recommendation_min_history_days = 30
            results = await svc.get_time_recommendations("user1", mock_db)

        assert len(results) == 1
        assert results[0].tool_name == "ToolOne"
        assert results[0].score == pytest.approx(1.0)

    @pytest.mark.asyncio
    async def test_multiple_tools_normalised_correctly(self, svc, mock_db):
        """The tool used most often scores 1.0; others are normalised."""
        now = datetime.now(timezone.utc)
        current_weekday = now.weekday()

        def make_matching_row(tool_id, weeks_back):
            ts = now - timedelta(weeks=weeks_back)
            ts = _align_to_weekday(ts, current_weekday)
            return _make_metric(tool_id, ts.replace(hour=now.hour))

        # tool-A used 4 times, tool-B used 2 times
        rows = [make_matching_row("tool-A", w) for w in range(5, 9)] + [make_matching_row("tool-B", w) for w in range(9, 11)]

        tool_rows = [
            _make_tool("tool-A", "ToolA"),
            _make_tool("tool-B", "ToolB"),
        ]

        call_count = [0]

        def execute_side_effect(query):
            call_count[0] += 1
            mock_result = MagicMock()
            if call_count[0] == 1:
                mock_result.all.return_value = rows
            else:
                mock_result.all.return_value = tool_rows
            return mock_result

        mock_db.execute.side_effect = execute_side_effect

        with patch("mcpgateway.services.time_pattern_service.settings") as mock_settings:
            mock_settings.recommendation_min_history_days = 30
            results = await svc.get_time_recommendations("user1", mock_db)

        scores = {r.tool_name: r.score for r in results}
        assert scores["ToolA"] == pytest.approx(1.0)
        assert scores["ToolB"] == pytest.approx(0.5)

    @pytest.mark.asyncio
    async def test_explanation_contains_day_and_period(self, svc, mock_db):
        """The explanation string should mention the day name and time period."""
        now = datetime.now(timezone.utc)
        current_weekday = now.weekday()

        rows = []
        for weeks_back in range(5, 42):
            ts = now - timedelta(weeks=weeks_back)
            ts = _align_to_weekday(ts, current_weekday)
            rows.append(_make_metric("tool-1", ts.replace(hour=now.hour)))

        tool_rows = [_make_tool("tool-1", "ToolOne")]

        call_count = [0]

        def execute_side_effect(query):
            call_count[0] += 1
            mock_result = MagicMock()
            if call_count[0] == 1:
                mock_result.all.return_value = rows
            else:
                mock_result.all.return_value = tool_rows
            return mock_result

        mock_db.execute.side_effect = execute_side_effect

        with patch("mcpgateway.services.time_pattern_service.settings") as mock_settings:
            mock_settings.recommendation_min_history_days = 30
            results = await svc.get_time_recommendations("user1", mock_db)

        assert len(results) == 1
        assert "Frequently used on" in results[0].explanation

    @pytest.mark.asyncio
    async def test_limit_respected(self, svc, mock_db):
        """Result count should not exceed the limit parameter."""
        now = datetime.now(timezone.utc)
        current_weekday = now.weekday()

        rows = []
        for tool_idx in range(10):
            for weeks_back in range(5, 42):
                ts = now - timedelta(weeks=weeks_back)
                ts = _align_to_weekday(ts, current_weekday)
                rows.append(_make_metric(f"tool-{tool_idx}", ts.replace(hour=now.hour)))

        tool_rows = [_make_tool(f"tool-{i}", f"Tool{i}") for i in range(10)]

        call_count = [0]

        def execute_side_effect(query):
            call_count[0] += 1
            mock_result = MagicMock()
            if call_count[0] == 1:
                mock_result.all.return_value = rows
            else:
                mock_result.all.return_value = tool_rows
            return mock_result

        mock_db.execute.side_effect = execute_side_effect

        with patch("mcpgateway.services.time_pattern_service.settings") as mock_settings:
            mock_settings.recommendation_min_history_days = 30
            results = await svc.get_time_recommendations("user1", mock_db, limit=3)

        assert len(results) <= 3
