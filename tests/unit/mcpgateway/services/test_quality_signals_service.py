# -*- coding: utf-8 -*-
"""Unit tests for quality_signals_service.

Tests cover:
- Error trend classification (improving / stable / degrading)
- Recovery rate calculation
- Completion rate calculation
- Abandonment rate calculation
- Days since last invocation
- Zero-invocation defaults
- Singleton accessor

Copyright 2025
SPDX-License-Identifier: Apache-2.0
"""

from contextlib import contextmanager
from datetime import datetime, timedelta, timezone
from unittest.mock import MagicMock, patch

import pytest

from mcpgateway.services.quality_signals_service import (
    QualitySignalsService,
    get_quality_signals_service,
    _IMPROVING_THRESHOLD,
    _DEGRADING_THRESHOLD,
    _RECOVERY_WINDOW_SECONDS,
    _ABANDONMENT_WINDOW_SECONDS,
)


# ---------------------------------------------------------------------------
# Helpers
# ---------------------------------------------------------------------------


def _make_service() -> QualitySignalsService:
    return QualitySignalsService()


def _mock_db():
    """Return a MagicMock that behaves like a SQLAlchemy Session."""
    db = MagicMock()
    db.execute.return_value.scalar.return_value = 0
    db.execute.return_value.all.return_value = []
    return db


# ---------------------------------------------------------------------------
# Error trend tests
# ---------------------------------------------------------------------------


class TestErrorTrend:
    def _svc_with_rates(self, rate_7d: float, rate_30d: float) -> QualitySignalsService:
        svc = _make_service()
        svc._error_rate = MagicMock(side_effect=[rate_7d, rate_30d])
        return svc

    def test_improving(self):
        # 7d rate is much lower than 30d baseline → improving
        svc = self._svc_with_rates(rate_7d=0.05, rate_30d=0.20)
        db = _mock_db()
        assert svc._error_trend(db, "tool-1") == "improving"

    def test_degrading(self):
        # 7d rate is much higher than 30d baseline → degrading
        svc = self._svc_with_rates(rate_7d=0.40, rate_30d=0.20)
        db = _mock_db()
        assert svc._error_trend(db, "tool-1") == "degrading"

    def test_stable(self):
        # 7d rate similar to 30d → stable
        svc = self._svc_with_rates(rate_7d=0.20, rate_30d=0.20)
        db = _mock_db()
        assert svc._error_trend(db, "tool-1") == "stable"

    def test_no_30d_baseline_no_7d_errors(self):
        svc = self._svc_with_rates(rate_7d=0.0, rate_30d=0.0)
        db = _mock_db()
        assert svc._error_trend(db, "tool-1") == "stable"

    def test_no_30d_baseline_with_7d_errors(self):
        svc = self._svc_with_rates(rate_7d=0.1, rate_30d=0.0)
        db = _mock_db()
        assert svc._error_trend(db, "tool-1") == "degrading"

    def test_improving_threshold_boundary(self):
        # Use exact values where 7d is strictly above the improving threshold
        # 7d = 0.19 > 0.20 * 0.9 = 0.18 → not improving, should be stable
        svc = self._svc_with_rates(rate_7d=0.19, rate_30d=0.20)
        db = _mock_db()
        result = svc._error_trend(db, "tool-1")
        assert result == "stable"

    def test_degrading_threshold_boundary(self):
        # Just above 1.1 threshold
        svc = self._svc_with_rates(rate_7d=0.221, rate_30d=0.20)
        db = _mock_db()
        result = svc._error_trend(db, "tool-1")
        assert result == "degrading"


# ---------------------------------------------------------------------------
# Recovery rate tests
# ---------------------------------------------------------------------------


class TestRecoveryRate:
    def test_no_failures_returns_zero(self):
        svc = _make_service()
        db = _mock_db()
        db.execute.return_value.all.return_value = []
        result = svc._recovery_rate(db, "tool-1")
        assert result == 0.0

    def test_all_failures_recovered(self):
        svc = _make_service()
        now = datetime.now(timezone.utc)

        failures = [
            (1, "user-a", now - timedelta(minutes=30)),
            (2, "user-b", now - timedelta(minutes=20)),
        ]

        # First call returns failures; subsequent calls return recovery counts
        db = _mock_db()
        db.execute.return_value.all.return_value = failures
        db.execute.return_value.scalar.return_value = 1  # each failure recovered

        result = svc._recovery_rate(db, "tool-1")
        assert result == 1.0

    def test_no_failures_recovered(self):
        svc = _make_service()
        now = datetime.now(timezone.utc)

        failures = [
            (1, "user-a", now - timedelta(minutes=30)),
        ]
        db = _mock_db()
        db.execute.return_value.all.return_value = failures
        db.execute.return_value.scalar.return_value = 0  # no recovery

        result = svc._recovery_rate(db, "tool-1")
        assert result == 0.0

    def test_partial_recovery(self):
        svc = _make_service()
        now = datetime.now(timezone.utc)

        failures = [
            (1, "user-a", now - timedelta(minutes=30)),
            (2, "user-b", now - timedelta(minutes=20)),
            (3, "user-c", now - timedelta(minutes=10)),
            (4, "user-d", now - timedelta(minutes=5)),
        ]
        db = _mock_db()
        db.execute.return_value.all.return_value = failures
        # Alternate: 2 recovered, 2 not
        scalar_returns = iter([1, 0, 1, 0])
        db.execute.return_value.scalar.side_effect = lambda: next(scalar_returns)

        result = svc._recovery_rate(db, "tool-1")
        assert result == pytest.approx(0.5, rel=1e-4)


# ---------------------------------------------------------------------------
# Completion rate tests
# ---------------------------------------------------------------------------


class TestCompletionRate:
    def test_no_invocations_returns_one(self):
        svc = _make_service()
        db = _mock_db()
        # total = 0
        db.execute.return_value.scalar.return_value = 0

        result = svc._completion_rate(db, "tool-1")
        assert result == 1.0

    def test_no_timeouts_returns_one(self):
        svc = _make_service()
        db = _mock_db()
        db.execute.return_value.scalar.side_effect = [10, 0]  # total=10, timeouts=0

        result = svc._completion_rate(db, "tool-1")
        assert result == 1.0

    def test_all_timeouts_returns_zero(self):
        svc = _make_service()
        db = _mock_db()
        db.execute.return_value.scalar.side_effect = [10, 10]  # total=10, timeouts=10

        result = svc._completion_rate(db, "tool-1")
        assert result == 0.0

    def test_half_timeouts(self):
        svc = _make_service()
        db = _mock_db()
        db.execute.return_value.scalar.side_effect = [10, 5]  # total=10, timeouts=5

        result = svc._completion_rate(db, "tool-1")
        assert result == pytest.approx(0.5, rel=1e-4)


# ---------------------------------------------------------------------------
# Abandonment rate tests
# ---------------------------------------------------------------------------


class TestAbandonmentRate:
    def test_no_events_returns_zero(self):
        svc = _make_service()
        db = _mock_db()
        db.execute.return_value.all.return_value = []

        result = svc._abandonment_rate(db, "tool-1")
        assert result == 0.0

    def test_all_abandoned(self):
        svc = _make_service()
        now = datetime.now(timezone.utc)
        events = [
            ("session-1", "user@example.com", now - timedelta(minutes=10)),
            ("session-2", "user@example.com", now - timedelta(minutes=5)),
        ]
        db = _mock_db()
        db.execute.return_value.all.return_value = events
        db.execute.return_value.scalar.return_value = 1  # each abandoned

        result = svc._abandonment_rate(db, "tool-1")
        assert result == 1.0

    def test_none_abandoned(self):
        svc = _make_service()
        now = datetime.now(timezone.utc)
        events = [("session-1", "user@example.com", now - timedelta(minutes=10))]
        db = _mock_db()
        db.execute.return_value.all.return_value = events
        db.execute.return_value.scalar.return_value = 0

        result = svc._abandonment_rate(db, "tool-1")
        assert result == 0.0


# ---------------------------------------------------------------------------
# Days since last invocation
# ---------------------------------------------------------------------------


class TestDaysSinceLastInvocation:
    def test_never_invoked_returns_none(self):
        svc = _make_service()
        db = _mock_db()
        db.execute.return_value.scalar.return_value = None

        result = svc._days_since_last_invocation(db, "tool-1")
        assert result is None

    def test_recent_invocation(self):
        svc = _make_service()
        db = _mock_db()
        last_ts = datetime.now(timezone.utc) - timedelta(hours=12)
        db.execute.return_value.scalar.return_value = last_ts

        result = svc._days_since_last_invocation(db, "tool-1")
        assert result is not None
        assert 0.4 < result < 0.6  # approximately 0.5 days

    def test_old_invocation(self):
        svc = _make_service()
        db = _mock_db()
        last_ts = datetime.now(timezone.utc) - timedelta(days=10)
        db.execute.return_value.scalar.return_value = last_ts

        result = svc._days_since_last_invocation(db, "tool-1")
        assert result is not None
        assert 9.9 < result < 10.1

    def test_naive_datetime_handled(self):
        """Naive (no tzinfo) timestamps should not raise."""
        svc = _make_service()
        db = _mock_db()
        # Return a naive datetime (no tzinfo) — strip tzinfo to simulate legacy DB rows
        last_ts = datetime.now(timezone.utc).replace(tzinfo=None) - timedelta(days=5)
        db.execute.return_value.scalar.return_value = last_ts

        result = svc._days_since_last_invocation(db, "tool-1")
        assert result is not None
        assert result > 0


# ---------------------------------------------------------------------------
# compute_quality_signals (integration)
# ---------------------------------------------------------------------------


class TestComputeQualitySignals:
    def test_returns_all_keys(self):
        svc = _make_service()

        with patch("mcpgateway.services.quality_signals_service.fresh_db_session") as mock_ctx:
            db = _mock_db()
            db.execute.return_value.all.return_value = []
            db.execute.return_value.scalar.return_value = None

            @contextmanager
            def _cm():
                yield db

            mock_ctx.side_effect = _cm

            result = svc.compute_quality_signals("tool-1")

        assert set(result.keys()) == {
            "tool_id",
            "error_trend",
            "recovery_rate",
            "completion_rate",
            "abandonment_rate",
            "days_since_last_invocation",
        }
        assert result["tool_id"] == "tool-1"

    def test_no_data_defaults(self):
        svc = _make_service()

        with patch("mcpgateway.services.quality_signals_service.fresh_db_session") as mock_ctx:
            db = _mock_db()
            db.execute.return_value.all.return_value = []
            db.execute.return_value.scalar.return_value = None

            @contextmanager
            def _cm():
                yield db

            mock_ctx.side_effect = _cm

            result = svc.compute_quality_signals("tool-never-used")

        assert result["error_trend"] == "stable"
        assert result["recovery_rate"] == 0.0
        assert result["completion_rate"] == 1.0
        assert result["abandonment_rate"] == 0.0
        assert result["days_since_last_invocation"] is None


# ---------------------------------------------------------------------------
# Singleton
# ---------------------------------------------------------------------------


class TestSingleton:
    def test_get_quality_signals_service_returns_same_instance(self):
        import mcpgateway.services.quality_signals_service as module

        module._quality_signals_service = None  # reset
        s1 = get_quality_signals_service()
        s2 = get_quality_signals_service()
        assert s1 is s2
        module._quality_signals_service = None  # cleanup
