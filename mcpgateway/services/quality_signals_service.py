# -*- coding: utf-8 -*-
"""Quality Signals Service for deriving tool health and quality indicators.

Computes behavioural quality signals from raw ``ToolMetric`` and
``ToolUsageEvent`` records:

- **error_trend**: Compares 7-day vs 30-day error rate to classify the tool as
  "improving", "stable", or "degrading".
- **recovery_rate**: Fraction of failures followed by a successful retry from
  the same user within 5 minutes (signals transient vs persistent errors).
- **completion_rate**: Fraction of invocations that complete without timing out
  (uses the ``error_type`` field of ``ToolUsageEvent``).
- **abandonment_rate**: Fraction of sessions where the user switches to a
  different tool within 2 minutes (signals low satisfaction).
- **days_since_last_invocation**: Staleness indicator.

All DB access is synchronous via ``fresh_db_session()``.

Copyright 2025
SPDX-License-Identifier: Apache-2.0
"""

import logging
from datetime import datetime, timedelta, timezone
from typing import Any, Dict, Optional

from sqlalchemy import func, select
from sqlalchemy.orm import Session

from mcpgateway.db import ToolMetric, ToolUsageEvent, fresh_db_session

logger = logging.getLogger(__name__)

# Thresholds used to classify error trend direction
_IMPROVING_THRESHOLD = 0.9  # 7d rate < 90% of 30d rate → improving
_DEGRADING_THRESHOLD = 1.1  # 7d rate > 110% of 30d rate → degrading

# Window for a successful "recovery" after a failure (seconds)
_RECOVERY_WINDOW_SECONDS = 300  # 5 minutes

# Window for classifying a tool-switch as "abandonment" (seconds)
_ABANDONMENT_WINDOW_SECONDS = 120  # 2 minutes


class QualitySignalsService:
    """Derive quality signals for a tool from its raw usage data.

    All methods open their own DB session and are safe to call from any context.
    """

    # ------------------------------------------------------------------
    # Public API
    # ------------------------------------------------------------------

    def compute_quality_signals(self, tool_id: str) -> Dict[str, Any]:
        """Compute all quality signals for a tool.

        Args:
            tool_id: The tool's UUID or identifier.

        Returns:
            Dict with keys: error_trend, recovery_rate, completion_rate,
            abandonment_rate, days_since_last_invocation.
        """
        with fresh_db_session() as db:
            error_trend = self._error_trend(db, tool_id)
            recovery_rate = self._recovery_rate(db, tool_id)
            completion_rate = self._completion_rate(db, tool_id)
            abandonment_rate = self._abandonment_rate(db, tool_id)
            days_inactive = self._days_since_last_invocation(db, tool_id)

        return {
            "tool_id": tool_id,
            "error_trend": error_trend,
            "recovery_rate": recovery_rate,
            "completion_rate": completion_rate,
            "abandonment_rate": abandonment_rate,
            "days_since_last_invocation": days_inactive,
        }

    # ------------------------------------------------------------------
    # Error trend
    # ------------------------------------------------------------------

    def _error_trend(self, db: Session, tool_id: str) -> str:
        """Classify error trend by comparing recent vs historical error rates.

        Args:
            db: Active SQLAlchemy session.
            tool_id: Tool identifier.

        Returns:
            One of ``"improving"``, ``"stable"``, or ``"degrading"``.
        """
        now = datetime.now(timezone.utc)
        cutoff_7d = now - timedelta(days=7)
        cutoff_30d = now - timedelta(days=30)

        rate_7d = self._error_rate(db, tool_id, cutoff_7d, now)
        rate_30d = self._error_rate(db, tool_id, cutoff_30d, now)

        if rate_30d == 0.0:
            # No historical baseline — treat as stable unless there are recent errors
            return "degrading" if rate_7d > 0.0 else "stable"

        if rate_7d < rate_30d * _IMPROVING_THRESHOLD:
            return "improving"
        if rate_7d > rate_30d * _DEGRADING_THRESHOLD:
            return "degrading"
        return "stable"

    def _error_rate(self, db: Session, tool_id: str, start: datetime, end: datetime) -> float:
        """Return the fraction of failed invocations in a time window.

        Args:
            db: Active SQLAlchemy session.
            tool_id: Tool identifier.
            start: Window start (inclusive).
            end: Window end (exclusive).

        Returns:
            float in [0.0, 1.0]. Returns 0.0 if there are no invocations.
        """
        total_stmt = select(func.count(ToolMetric.id)).where(
            ToolMetric.tool_id == tool_id,
            ToolMetric.timestamp >= start,
            ToolMetric.timestamp < end,
        )
        total = db.execute(total_stmt).scalar() or 0
        if total == 0:
            return 0.0

        success_sum_stmt = select(func.sum(ToolMetric.is_success.cast("integer"))).where(
            ToolMetric.tool_id == tool_id,
            ToolMetric.timestamp >= start,
            ToolMetric.timestamp < end,
        )
        success_count = db.execute(success_sum_stmt).scalar() or 0
        failures = total - int(success_count)
        return round(failures / total, 6)

    # ------------------------------------------------------------------
    # Recovery rate
    # ------------------------------------------------------------------

    def _recovery_rate(self, db: Session, tool_id: str) -> float:
        """Fraction of failures followed by a successful retry within 5 minutes.

        Pulls all failures in the last 30 days, then for each failure checks
        whether the same ``user_id`` had a successful invocation of the same
        tool within ``_RECOVERY_WINDOW_SECONDS``.

        Args:
            db: Active SQLAlchemy session.
            tool_id: Tool identifier.

        Returns:
            float in [0.0, 1.0].
        """
        cutoff = datetime.now(timezone.utc) - timedelta(days=30)
        recovery_window = timedelta(seconds=_RECOVERY_WINDOW_SECONDS)

        # Fetch all failures with a user_id
        failures_stmt = (
            select(ToolMetric.id, ToolMetric.user_id, ToolMetric.timestamp)
            .where(
                ToolMetric.tool_id == tool_id,
                ToolMetric.is_success.is_(False),
                ToolMetric.timestamp >= cutoff,
                ToolMetric.user_id.isnot(None),
            )
            .order_by(ToolMetric.timestamp)
        )
        failures = db.execute(failures_stmt).all()

        if not failures:
            return 0.0

        recovered = 0
        for _, user_id, fail_ts in failures:
            window_end = fail_ts + recovery_window
            recovery_stmt = (
                select(func.count(ToolMetric.id))
                .where(
                    ToolMetric.tool_id == tool_id,
                    ToolMetric.user_id == user_id,
                    ToolMetric.is_success.is_(True),
                    ToolMetric.timestamp > fail_ts,
                    ToolMetric.timestamp <= window_end,
                )
            )
            count = db.execute(recovery_stmt).scalar() or 0
            if count > 0:
                recovered += 1

        return round(recovered / len(failures), 4)

    # ------------------------------------------------------------------
    # Completion rate
    # ------------------------------------------------------------------

    def _completion_rate(self, db: Session, tool_id: str) -> float:
        """Fraction of invocations that complete without timing out.

        Uses ``ToolUsageEvent.error_type`` to identify timeouts. An event is
        "complete" when its ``error_type`` is not ``"timeout"``.

        Args:
            db: Active SQLAlchemy session.
            tool_id: Tool identifier.

        Returns:
            float in [0.0, 1.0]. Returns 1.0 if there are no invocations.
        """
        cutoff = datetime.now(timezone.utc) - timedelta(days=30)

        total_stmt = select(func.count(ToolUsageEvent.id)).where(
            ToolUsageEvent.tool_id == tool_id,
            ToolUsageEvent.timestamp >= cutoff,
        )
        total = db.execute(total_stmt).scalar() or 0

        if total == 0:
            return 1.0

        timeout_stmt = select(func.count(ToolUsageEvent.id)).where(
            ToolUsageEvent.tool_id == tool_id,
            ToolUsageEvent.timestamp >= cutoff,
            ToolUsageEvent.error_type == "timeout",
        )
        timeouts = db.execute(timeout_stmt).scalar() or 0

        completed = total - timeouts
        return round(completed / total, 4)

    # ------------------------------------------------------------------
    # Abandonment rate
    # ------------------------------------------------------------------

    def _abandonment_rate(self, db: Session, tool_id: str) -> float:
        """Fraction of sessions where the user switches to a different tool within 2 minutes.

        Only considers sessions that have a non-null ``session_id``. An
        "abandonment" occurs when the same session invokes a *different* tool
        within ``_ABANDONMENT_WINDOW_SECONDS`` after invoking this tool.

        Args:
            db: Active SQLAlchemy session.
            tool_id: Tool identifier.

        Returns:
            float in [0.0, 1.0].
        """
        cutoff = datetime.now(timezone.utc) - timedelta(days=30)
        abandon_window = timedelta(seconds=_ABANDONMENT_WINDOW_SECONDS)

        # Get all events for this tool that have a session_id
        events_stmt = (
            select(ToolUsageEvent.session_id, ToolUsageEvent.user_email, ToolUsageEvent.timestamp)
            .where(
                ToolUsageEvent.tool_id == tool_id,
                ToolUsageEvent.timestamp >= cutoff,
                ToolUsageEvent.session_id.isnot(None),
            )
            .order_by(ToolUsageEvent.timestamp)
        )
        events = db.execute(events_stmt).all()

        if not events:
            return 0.0

        abandoned = 0
        for session_id, user_email, event_ts in events:
            window_end = event_ts + abandon_window
            switch_stmt = (
                select(func.count(ToolUsageEvent.id))
                .where(
                    ToolUsageEvent.session_id == session_id,
                    ToolUsageEvent.user_email == user_email,
                    ToolUsageEvent.tool_id != tool_id,
                    ToolUsageEvent.timestamp > event_ts,
                    ToolUsageEvent.timestamp <= window_end,
                )
            )
            count = db.execute(switch_stmt).scalar() or 0
            if count > 0:
                abandoned += 1

        return round(abandoned / len(events), 4)

    # ------------------------------------------------------------------
    # Days since last invocation
    # ------------------------------------------------------------------

    def _days_since_last_invocation(self, db: Session, tool_id: str) -> Optional[float]:
        """Return days elapsed since the last recorded invocation.

        Args:
            db: Active SQLAlchemy session.
            tool_id: Tool identifier.

        Returns:
            Float number of days, or None if the tool has never been invoked.
        """
        stmt = select(func.max(ToolMetric.timestamp)).where(ToolMetric.tool_id == tool_id)
        last_ts = db.execute(stmt).scalar()

        if last_ts is None:
            return None

        if last_ts.tzinfo is None:
            last_ts = last_ts.replace(tzinfo=timezone.utc)

        delta = datetime.now(timezone.utc) - last_ts
        return round(delta.total_seconds() / 86400, 2)


# ---------------------------------------------------------------------------
# Singleton
# ---------------------------------------------------------------------------

_quality_signals_service: Optional[QualitySignalsService] = None


def get_quality_signals_service() -> QualitySignalsService:
    """Return the singleton QualitySignalsService instance.

    Returns:
        QualitySignalsService: Shared service instance.
    """
    global _quality_signals_service  # noqa: PLW0603
    if _quality_signals_service is None:
        _quality_signals_service = QualitySignalsService()
    return _quality_signals_service
