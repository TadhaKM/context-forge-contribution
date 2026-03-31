# -*- coding: utf-8 -*-
"""Anomaly Detection Service for tool usage, error rates, and latency.

Detects:
- Usage drops: Recent average invocations < baseline - (N × std_dev)
- Error spikes: Recent error rate > N× baseline AND above minimum threshold
- Latency degradation: Recent p95 > N× baseline p95

Runs as a periodic background task and persists detected anomalies.

Copyright 2025
SPDX-License-Identifier: Apache-2.0
"""

import asyncio
import logging
import math
from datetime import datetime, timedelta, timezone
from typing import Any, Dict, List, Optional

from sqlalchemy import func, select
from sqlalchemy.orm import Session

from mcpgateway.config import settings

logger = logging.getLogger(__name__)


class AnomalyDetectionService:
    """Detects anomalies in tool usage, error rates, and latency."""

    def __init__(self) -> None:
        self._task: Optional[asyncio.Task] = None

    # ------------------------------------------------------------------
    # Public API
    # ------------------------------------------------------------------

    def detect_anomalies(self, db: Session, tool_id: str) -> List[Dict[str, Any]]:
        """Run anomaly detection for a single tool.

        Returns a list of anomaly dicts (may be empty).
        """
        from mcpgateway.db import ToolMetricsHourly  # pylint: disable=import-outside-toplevel

        now = datetime.now(timezone.utc)
        baseline_start = now - timedelta(hours=settings.anomaly_baseline_hours)
        recent_start = now - timedelta(hours=settings.anomaly_recent_hours)

        baseline_rows = (
            db.execute(
                select(
                    ToolMetricsHourly.total_count,
                    ToolMetricsHourly.success_count,
                    ToolMetricsHourly.failure_count,
                    ToolMetricsHourly.p95_response_time,
                ).where(
                    ToolMetricsHourly.tool_id == tool_id,
                    ToolMetricsHourly.hour_start >= baseline_start,
                    ToolMetricsHourly.hour_start < recent_start,
                )
            ).all()
        )

        recent_rows = (
            db.execute(
                select(
                    ToolMetricsHourly.total_count,
                    ToolMetricsHourly.success_count,
                    ToolMetricsHourly.failure_count,
                    ToolMetricsHourly.p95_response_time,
                ).where(
                    ToolMetricsHourly.tool_id == tool_id,
                    ToolMetricsHourly.hour_start >= recent_start,
                )
            ).all()
        )

        if not baseline_rows or not recent_rows:
            return []

        anomalies: List[Dict[str, Any]] = []

        # --- Usage drop detection ---
        usage_anomaly = self._detect_usage_drop(baseline_rows, recent_rows)
        if usage_anomaly:
            usage_anomaly["tool_id"] = tool_id
            anomalies.append(usage_anomaly)

        # --- Error spike detection ---
        error_anomaly = self._detect_error_spike(baseline_rows, recent_rows)
        if error_anomaly:
            error_anomaly["tool_id"] = tool_id
            anomalies.append(error_anomaly)

        # --- Latency spike detection ---
        latency_anomaly = self._detect_latency_spike(baseline_rows, recent_rows)
        if latency_anomaly:
            latency_anomaly["tool_id"] = tool_id
            anomalies.append(latency_anomaly)

        return anomalies

    def detect_all(self, db: Session) -> List[Dict[str, Any]]:
        """Run anomaly detection across all active tools.

        Returns all detected anomalies.
        """
        from mcpgateway.db import Tool  # pylint: disable=import-outside-toplevel

        tool_ids = [
            r[0]
            for r in db.execute(
                select(Tool.id).where(Tool.enabled.is_(True))
            ).all()
        ]

        all_anomalies: List[Dict[str, Any]] = []
        for tool_id in tool_ids:
            try:
                anomalies = self.detect_anomalies(db, tool_id)
                all_anomalies.extend(anomalies)
            except Exception as e:
                logger.warning(f"Anomaly detection failed for tool {tool_id}: {e}")

        return all_anomalies

    def persist_anomalies(self, db: Session, anomalies: List[Dict[str, Any]]) -> int:
        """Persist detected anomalies to the database. Returns count persisted."""
        from mcpgateway.db import UsageAnomaly  # pylint: disable=import-outside-toplevel

        count = 0
        for anomaly in anomalies:
            # Avoid duplicating very recent anomalies for the same tool+type
            recent_cutoff = datetime.now(timezone.utc) - timedelta(hours=settings.anomaly_recent_hours)
            existing = (
                db.query(UsageAnomaly)
                .filter(
                    UsageAnomaly.tool_id == anomaly["tool_id"],
                    UsageAnomaly.anomaly_type == anomaly["anomaly_type"],
                    UsageAnomaly.detected_at >= recent_cutoff,
                    UsageAnomaly.resolved_at.is_(None),
                )
                .first()
            )
            if existing:
                continue

            row = UsageAnomaly(
                tool_id=anomaly["tool_id"],
                anomaly_type=anomaly["anomaly_type"],
                severity=anomaly["severity"],
                description=anomaly["description"],
                baseline_value=anomaly["baseline_value"],
                observed_value=anomaly["observed_value"],
            )
            db.add(row)
            count += 1

        if count:
            db.flush()
        return count

    def resolve_stale_anomalies(self, db: Session) -> int:
        """Mark anomalies as resolved if current metrics are back to normal."""
        from mcpgateway.db import UsageAnomaly  # pylint: disable=import-outside-toplevel

        now = datetime.now(timezone.utc)
        stale_cutoff = now - timedelta(hours=settings.anomaly_recent_hours * 2)

        unresolved = (
            db.query(UsageAnomaly)
            .filter(
                UsageAnomaly.resolved_at.is_(None),
                UsageAnomaly.detected_at < stale_cutoff,
            )
            .all()
        )

        resolved = 0
        for anomaly in unresolved:
            # Re-check if the anomaly still exists
            current = self.detect_anomalies(db, anomaly.tool_id)
            matching = [a for a in current if a["anomaly_type"] == anomaly.anomaly_type]
            if not matching:
                anomaly.resolved_at = now
                resolved += 1

        if resolved:
            db.flush()
        return resolved

    # ------------------------------------------------------------------
    # Background task
    # ------------------------------------------------------------------

    async def start_background_task(self, interval: Optional[int] = None) -> None:
        """Start the periodic anomaly detection background task."""
        if self._task and not self._task.done():
            return
        self._task = asyncio.create_task(self._run_loop(interval))

    async def stop_background_task(self) -> None:
        """Stop the background task."""
        if self._task and not self._task.done():
            self._task.cancel()
            try:
                await self._task
            except asyncio.CancelledError:
                pass
            self._task = None

    async def _run_loop(self, interval: Optional[int] = None) -> None:
        """Periodic detection loop."""
        from mcpgateway.db import fresh_db_session  # pylint: disable=import-outside-toplevel

        sleep_seconds = interval or settings.anomaly_detection_interval_seconds
        logger.info(f"Anomaly detection background task started (interval={sleep_seconds}s)")

        while True:
            try:
                await asyncio.sleep(sleep_seconds)
                logger.info("Running anomaly detection scan...")

                with fresh_db_session() as db:
                    anomalies = self.detect_all(db)
                    persisted = self.persist_anomalies(db, anomalies)
                    resolved = self.resolve_stale_anomalies(db)
                    db.commit()

                    logger.info(
                        f"Anomaly detection complete: {len(anomalies)} detected, "
                        f"{persisted} new, {resolved} resolved"
                    )

                    # Trigger alerts for unnotified high/critical anomalies
                    if settings.alerting_enabled:
                        await self._send_alerts(db)

            except asyncio.CancelledError:
                raise
            except Exception as e:
                logger.error(f"Anomaly detection loop error: {e}", exc_info=True)

    async def _send_alerts(self, db: Session) -> None:
        """Send alerts for unnotified high/critical anomalies."""
        try:
            from mcpgateway.services.alerting_service import get_alerting_service  # pylint: disable=import-outside-toplevel

            alerting = get_alerting_service()
            await alerting.send_anomaly_alerts(db)
        except Exception as e:
            logger.warning(f"Failed to send anomaly alerts: {e}")

    # ------------------------------------------------------------------
    # Detection algorithms
    # ------------------------------------------------------------------

    def _detect_usage_drop(self, baseline_rows, recent_rows) -> Optional[Dict[str, Any]]:
        """Detect usage drop: recent avg < baseline avg - (N × std_dev)."""
        baseline_counts = [r.total_count for r in baseline_rows]
        recent_counts = [r.total_count for r in recent_rows]

        if not baseline_counts or not recent_counts:
            return None

        baseline_avg = sum(baseline_counts) / len(baseline_counts)
        recent_avg = sum(recent_counts) / len(recent_counts)

        if baseline_avg == 0:
            return None

        # Standard deviation of baseline
        variance = sum((c - baseline_avg) ** 2 for c in baseline_counts) / len(baseline_counts)
        std_dev = math.sqrt(variance)

        threshold = baseline_avg - (settings.anomaly_usage_drop_std_multiplier * std_dev)

        if recent_avg < threshold and threshold > 0:
            drop_pct = round((1 - recent_avg / baseline_avg) * 100, 1)
            severity = self._usage_drop_severity(drop_pct)
            return {
                "anomaly_type": "usage_drop",
                "severity": severity,
                "description": f"Usage dropped {drop_pct}% vs 7d baseline (avg {recent_avg:.1f}/hr vs {baseline_avg:.1f}/hr)",
                "baseline_value": round(baseline_avg, 2),
                "observed_value": round(recent_avg, 2),
            }

        return None

    def _detect_error_spike(self, baseline_rows, recent_rows) -> Optional[Dict[str, Any]]:
        """Detect error spike: recent error rate > N× baseline AND > min threshold."""
        baseline_total = sum(r.total_count for r in baseline_rows)
        baseline_failures = sum(r.failure_count for r in baseline_rows)
        recent_total = sum(r.total_count for r in recent_rows)
        recent_failures = sum(r.failure_count for r in recent_rows)

        if baseline_total == 0 or recent_total == 0:
            return None

        baseline_rate = baseline_failures / baseline_total
        recent_rate = recent_failures / recent_total

        if recent_rate < settings.anomaly_error_spike_min_rate:
            return None

        # Avoid division by zero when baseline has no errors
        if baseline_rate == 0:
            if recent_rate >= settings.anomaly_error_spike_min_rate:
                factor = float("inf")
            else:
                return None
        else:
            factor = recent_rate / baseline_rate

        if factor >= settings.anomaly_error_spike_multiplier:
            severity = self._error_spike_severity(recent_rate, factor)
            factor_str = f"{factor:.1f}" if factor != float("inf") else "∞"
            return {
                "anomaly_type": "error_spike",
                "severity": severity,
                "description": (
                    f"Error rate {recent_rate:.1%} is {factor_str}× baseline "
                    f"({baseline_rate:.1%})"
                ),
                "baseline_value": round(baseline_rate, 4),
                "observed_value": round(recent_rate, 4),
            }

        return None

    def _detect_latency_spike(self, baseline_rows, recent_rows) -> Optional[Dict[str, Any]]:
        """Detect latency spike: recent p95 > N× baseline p95."""
        baseline_p95 = [r.p95_response_time for r in baseline_rows if r.p95_response_time is not None]
        recent_p95 = [r.p95_response_time for r in recent_rows if r.p95_response_time is not None]

        if not baseline_p95 or not recent_p95:
            return None

        baseline_avg_p95 = sum(baseline_p95) / len(baseline_p95)
        recent_avg_p95 = sum(recent_p95) / len(recent_p95)

        if baseline_avg_p95 == 0:
            return None

        factor = recent_avg_p95 / baseline_avg_p95

        if factor >= settings.anomaly_latency_spike_multiplier:
            severity = self._latency_spike_severity(factor, recent_avg_p95)
            return {
                "anomaly_type": "latency_spike",
                "severity": severity,
                "description": (
                    f"P95 latency {recent_avg_p95 * 1000:.0f}ms is {factor:.1f}× baseline "
                    f"({baseline_avg_p95 * 1000:.0f}ms)"
                ),
                "baseline_value": round(baseline_avg_p95, 4),
                "observed_value": round(recent_avg_p95, 4),
            }

        return None

    # ------------------------------------------------------------------
    # Severity classification
    # ------------------------------------------------------------------

    @staticmethod
    def _usage_drop_severity(drop_pct: float) -> str:
        if drop_pct >= 80:
            return "critical"
        if drop_pct >= 50:
            return "high"
        if drop_pct >= 30:
            return "medium"
        return "low"

    @staticmethod
    def _error_spike_severity(rate: float, factor: float) -> str:
        if rate >= 0.50 or factor >= 10:
            return "critical"
        if rate >= 0.25 or factor >= 5:
            return "high"
        if rate >= 0.10 or factor >= 3:
            return "medium"
        return "low"

    @staticmethod
    def _latency_spike_severity(factor: float, p95_seconds: float) -> str:
        if factor >= 5 or p95_seconds > 10:
            return "critical"
        if factor >= 3 or p95_seconds > 5:
            return "high"
        if factor >= 2:
            return "medium"
        return "low"


# Singleton
_anomaly_service: Optional[AnomalyDetectionService] = None


def get_anomaly_detection_service() -> AnomalyDetectionService:
    """Get the singleton AnomalyDetectionService instance."""
    global _anomaly_service
    if _anomaly_service is None:
        _anomaly_service = AnomalyDetectionService()
    return _anomaly_service
