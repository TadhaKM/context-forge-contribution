# -*- coding: utf-8 -*-
"""Owner Dashboard Service for tool analytics, timelines, and improvement suggestions.

Aggregates comprehensive dashboard data including usage/error timelines,
latency histograms, top users, retention curves, category benchmarks,
quality signals, and actionable improvement suggestions.

Copyright 2025
SPDX-License-Identifier: Apache-2.0
"""

import logging
from datetime import datetime, timedelta, timezone
from typing import Any, Dict, List, Optional

from sqlalchemy import case, func, select
from sqlalchemy.orm import Session

from mcpgateway.config import settings

logger = logging.getLogger(__name__)

PERIOD_HOURS = {"24h": 24, "7d": 168, "30d": 720}


class DashboardService:
    """Builds comprehensive dashboard data for tool owners."""

    def build_dashboard(self, db: Session, tool_id: str, period: str = "7d") -> Dict[str, Any]:
        """Build a complete owner dashboard for a tool.

        Args:
            db: Database session.
            tool_id: Tool UUID.
            period: One of '24h', '7d', '30d'.

        Returns:
            Dict with overview, timelines, histogram, top_users,
            retention, benchmarks, quality_signals, anomalies, suggestions.
        """
        hours = PERIOD_HOURS.get(period, PERIOD_HOURS["7d"])
        cutoff = datetime.now(timezone.utc) - timedelta(hours=hours)

        dashboard: Dict[str, Any] = {
            "tool_id": tool_id,
            "period": period,
            "generated_at": datetime.now(timezone.utc).isoformat(),
        }

        dashboard["overview"] = self._build_overview(db, tool_id, cutoff)
        dashboard["usage_timeline"] = self._build_usage_timeline(db, tool_id, cutoff)
        dashboard["error_timeline"] = self._build_error_timeline(db, tool_id, cutoff)
        dashboard["latency_histogram"] = self._build_latency_histogram(db, tool_id, cutoff)
        dashboard["top_users"] = self._build_top_users(db, tool_id, cutoff)
        dashboard["retention"] = self._build_retention_curve(db, tool_id)
        dashboard["category_benchmarks"] = self._build_category_benchmarks(db, tool_id, cutoff)
        dashboard["quality_signals"] = self._build_quality_signals(db, tool_id, cutoff)
        dashboard["anomalies"] = self._build_recent_anomalies(db, tool_id)
        dashboard["suggestions"] = self.generate_suggestions(dashboard)

        return dashboard

    # ------------------------------------------------------------------
    # Overview
    # ------------------------------------------------------------------

    def _build_overview(self, db: Session, tool_id: str, cutoff: datetime) -> Dict[str, Any]:
        from mcpgateway.db import ToolMetricsHourly, ToolUsageEvent  # pylint: disable=import-outside-toplevel

        stmt = (
            select(
                func.sum(ToolMetricsHourly.total_count).label("total"),
                func.sum(ToolMetricsHourly.success_count).label("success"),
                func.sum(ToolMetricsHourly.failure_count).label("failure"),
                func.avg(ToolMetricsHourly.avg_response_time).label("avg_latency"),
            )
            .where(ToolMetricsHourly.tool_id == tool_id, ToolMetricsHourly.hour_start >= cutoff)
        )
        row = db.execute(stmt).one_or_none()

        total = int(row.total) if row and row.total else 0
        success = int(row.success) if row and row.success else 0

        # Unique users
        user_stmt = (
            select(func.count(func.distinct(ToolUsageEvent.user_email)))
            .where(ToolUsageEvent.tool_id == tool_id, ToolUsageEvent.timestamp >= cutoff)
        )
        unique_users = db.execute(user_stmt).scalar() or 0

        return {
            "invocations": total,
            "users": unique_users,
            "success_rate": round(success / total, 4) if total else 0.0,
            "avg_latency_ms": round(row.avg_latency * 1000, 2) if row and row.avg_latency else 0.0,
        }

    # ------------------------------------------------------------------
    # Usage timeline
    # ------------------------------------------------------------------

    def _build_usage_timeline(self, db: Session, tool_id: str, cutoff: datetime) -> List[Dict[str, Any]]:
        from mcpgateway.db import ToolMetricsHourly, ToolUsageEvent  # pylint: disable=import-outside-toplevel

        stmt = (
            select(
                ToolMetricsHourly.hour_start,
                ToolMetricsHourly.total_count,
            )
            .where(ToolMetricsHourly.tool_id == tool_id, ToolMetricsHourly.hour_start >= cutoff)
            .order_by(ToolMetricsHourly.hour_start)
        )
        rows = db.execute(stmt).all()

        timeline = []
        for r in rows:
            # Count unique users per hour from ToolUsageEvent
            hour_end = r.hour_start + timedelta(hours=1)
            user_count = db.execute(
                select(func.count(func.distinct(ToolUsageEvent.user_email)))
                .where(
                    ToolUsageEvent.tool_id == tool_id,
                    ToolUsageEvent.timestamp >= r.hour_start,
                    ToolUsageEvent.timestamp < hour_end,
                )
            ).scalar() or 0

            timeline.append({
                "hour": r.hour_start.isoformat(),
                "invocations": r.total_count,
                "unique_users": user_count,
            })

        return timeline

    # ------------------------------------------------------------------
    # Error timeline
    # ------------------------------------------------------------------

    def _build_error_timeline(self, db: Session, tool_id: str, cutoff: datetime) -> List[Dict[str, Any]]:
        from mcpgateway.db import ToolMetricsHourly  # pylint: disable=import-outside-toplevel

        stmt = (
            select(
                ToolMetricsHourly.hour_start,
                ToolMetricsHourly.total_count,
                ToolMetricsHourly.failure_count,
            )
            .where(ToolMetricsHourly.tool_id == tool_id, ToolMetricsHourly.hour_start >= cutoff)
            .order_by(ToolMetricsHourly.hour_start)
        )
        rows = db.execute(stmt).all()

        return [
            {
                "hour": r.hour_start.isoformat(),
                "errors": r.failure_count,
                "error_rate": round(r.failure_count / r.total_count, 4) if r.total_count else 0.0,
            }
            for r in rows
        ]

    # ------------------------------------------------------------------
    # Latency histogram
    # ------------------------------------------------------------------

    def _build_latency_histogram(self, db: Session, tool_id: str, cutoff: datetime) -> Dict[str, int]:
        from mcpgateway.db import ToolMetric  # pylint: disable=import-outside-toplevel

        # Bucket boundaries in seconds
        buckets = [
            ("<100ms", 0, 0.1),
            ("100-500ms", 0.1, 0.5),
            ("500ms-1s", 0.5, 1.0),
            ("1-5s", 1.0, 5.0),
            (">5s", 5.0, None),
        ]

        result = {}
        for label, low, high in buckets:
            conditions = [
                ToolMetric.tool_id == tool_id,
                ToolMetric.timestamp >= cutoff,
                ToolMetric.response_time >= low,
            ]
            if high is not None:
                conditions.append(ToolMetric.response_time < high)

            count = db.execute(
                select(func.count(ToolMetric.id)).where(*conditions)
            ).scalar() or 0
            result[label] = count

        return result

    # ------------------------------------------------------------------
    # Top users
    # ------------------------------------------------------------------

    def _build_top_users(self, db: Session, tool_id: str, cutoff: datetime, limit: int = 10) -> List[Dict[str, Any]]:
        from mcpgateway.db import ToolUsageEvent  # pylint: disable=import-outside-toplevel

        stmt = (
            select(
                ToolUsageEvent.user_email,
                func.count(ToolUsageEvent.id).label("invocations"),
            )
            .where(ToolUsageEvent.tool_id == tool_id, ToolUsageEvent.timestamp >= cutoff)
            .group_by(ToolUsageEvent.user_email)
            .order_by(func.count(ToolUsageEvent.id).desc())
            .limit(limit)
        )
        rows = db.execute(stmt).all()

        return [
            {"user": r.user_email, "invocations": r.invocations}
            for r in rows
        ]

    # ------------------------------------------------------------------
    # Retention curve
    # ------------------------------------------------------------------

    def _build_retention_curve(self, db: Session, tool_id: str) -> Dict[str, float]:
        from mcpgateway.db import ToolUsageEvent  # pylint: disable=import-outside-toplevel

        now = datetime.now(timezone.utc)
        retention = {}

        for label, days in [("1d", 1), ("7d", 7), ("30d", 30)]:
            window_start = now - timedelta(days=days * 2)
            window_mid = now - timedelta(days=days)

            # Users in initial window
            initial_users = db.execute(
                select(func.count(func.distinct(ToolUsageEvent.user_email)))
                .where(
                    ToolUsageEvent.tool_id == tool_id,
                    ToolUsageEvent.timestamp >= window_start,
                    ToolUsageEvent.timestamp < window_mid,
                )
            ).scalar() or 0

            if initial_users == 0:
                retention[label] = 0.0
                continue

            # Users who came back after the midpoint
            returning_users_subq = (
                select(ToolUsageEvent.user_email)
                .where(
                    ToolUsageEvent.tool_id == tool_id,
                    ToolUsageEvent.timestamp >= window_start,
                    ToolUsageEvent.timestamp < window_mid,
                )
                .distinct()
                .subquery()
            )

            returning = db.execute(
                select(func.count(func.distinct(ToolUsageEvent.user_email)))
                .where(
                    ToolUsageEvent.tool_id == tool_id,
                    ToolUsageEvent.timestamp >= window_mid,
                    ToolUsageEvent.user_email.in_(select(returning_users_subq.c.user_email)),
                )
            ).scalar() or 0

            retention[label] = round(returning / initial_users, 4)

        return retention

    # ------------------------------------------------------------------
    # Category benchmarks
    # ------------------------------------------------------------------

    def _build_category_benchmarks(
        self, db: Session, tool_id: str, cutoff: datetime
    ) -> Optional[Dict[str, Any]]:
        from mcpgateway.db import Tool, ToolMetricsHourly, ToolRankingScore  # pylint: disable=import-outside-toplevel

        # Get this tool's category
        tool = db.query(Tool).filter(Tool.id == tool_id).first()
        if not tool:
            return None

        # Use tags or a category-like field
        ranking = db.execute(
            select(ToolRankingScore).where(ToolRankingScore.tool_id == tool_id)
        ).scalar_one_or_none()

        category = ranking.category if ranking else None
        if not category:
            return None

        # Get all tools in this category
        category_tool_ids = [
            r.tool_id
            for r in db.execute(
                select(ToolRankingScore.tool_id).where(ToolRankingScore.category == category)
            ).all()
        ]

        if len(category_tool_ids) < 2:
            return None

        # Category averages
        cat_stmt = (
            select(
                func.avg(
                    func.cast(ToolMetricsHourly.success_count, db.bind.dialect.name != "sqlite" and "FLOAT" or None)
                    if False
                    else (ToolMetricsHourly.success_count * 1.0 / func.nullif(ToolMetricsHourly.total_count, 0))
                ).label("avg_success_rate"),
                func.avg(ToolMetricsHourly.avg_response_time).label("avg_latency"),
                func.avg(ToolMetricsHourly.total_count).label("avg_usage"),
            )
            .where(
                ToolMetricsHourly.tool_id.in_(category_tool_ids),
                ToolMetricsHourly.hour_start >= cutoff,
            )
        )
        cat_row = db.execute(cat_stmt).one_or_none()

        # This tool's averages
        tool_stmt = (
            select(
                func.avg(
                    ToolMetricsHourly.success_count * 1.0 / func.nullif(ToolMetricsHourly.total_count, 0)
                ).label("success_rate"),
                func.avg(ToolMetricsHourly.avg_response_time).label("latency"),
                func.avg(ToolMetricsHourly.total_count).label("usage"),
            )
            .where(ToolMetricsHourly.tool_id == tool_id, ToolMetricsHourly.hour_start >= cutoff)
        )
        tool_row = db.execute(tool_stmt).one_or_none()

        return {
            "category": category,
            "tools_in_category": len(category_tool_ids),
            "category_avg_success_rate": round(float(cat_row.avg_success_rate or 0), 4),
            "tool_success_rate": round(float(tool_row.success_rate or 0), 4) if tool_row else 0.0,
            "category_avg_latency_ms": round(float(cat_row.avg_latency or 0) * 1000, 2),
            "tool_latency_ms": round(float(tool_row.latency or 0) * 1000, 2) if tool_row else 0.0,
            "category_avg_usage": round(float(cat_row.avg_usage or 0), 1),
            "tool_usage": round(float(tool_row.usage or 0), 1) if tool_row else 0.0,
        }

    # ------------------------------------------------------------------
    # Quality signals
    # ------------------------------------------------------------------

    def _build_quality_signals(self, db: Session, tool_id: str, cutoff: datetime) -> Dict[str, Any]:
        from mcpgateway.db import ToolMetricsHourly  # pylint: disable=import-outside-toplevel

        rows = (
            db.execute(
                select(
                    ToolMetricsHourly.hour_start,
                    ToolMetricsHourly.total_count,
                    ToolMetricsHourly.failure_count,
                    ToolMetricsHourly.success_count,
                )
                .where(ToolMetricsHourly.tool_id == tool_id, ToolMetricsHourly.hour_start >= cutoff)
                .order_by(ToolMetricsHourly.hour_start)
            ).all()
        )

        if not rows:
            return {
                "error_trend": "unknown",
                "recovery_rate": 0.0,
                "completion_rate": 0.0,
                "abandonment_rate": 0.0,
            }

        # Error trend: compare first half vs second half
        mid = len(rows) // 2
        first_half = rows[:mid] if mid else rows
        second_half = rows[mid:] if mid else rows

        first_error_rate = self._avg_error_rate(first_half)
        second_error_rate = self._avg_error_rate(second_half)

        if second_error_rate > first_error_rate * 1.2:
            error_trend = "degrading"
        elif second_error_rate < first_error_rate * 0.8:
            error_trend = "improving"
        else:
            error_trend = "stable"

        total = sum(r.total_count for r in rows)
        success = sum(r.success_count for r in rows)
        failure = sum(r.failure_count for r in rows)

        completion_rate = round(success / total, 4) if total else 0.0
        abandonment_rate = round(failure / total, 4) if total else 0.0

        # Recovery rate: of failures followed by successes in next hour
        recovery_rate = 0.0
        if failure > 0 and len(rows) >= 2:
            recoveries = 0
            for i in range(len(rows) - 1):
                if rows[i].failure_count > 0 and rows[i + 1].success_count > 0:
                    recoveries += 1
            failure_hours = sum(1 for r in rows[:-1] if r.failure_count > 0)
            recovery_rate = round(recoveries / failure_hours, 4) if failure_hours else 0.0

        return {
            "error_trend": error_trend,
            "recovery_rate": recovery_rate,
            "completion_rate": completion_rate,
            "abandonment_rate": abandonment_rate,
        }

    @staticmethod
    def _avg_error_rate(rows) -> float:
        total = sum(r.total_count for r in rows)
        failures = sum(r.failure_count for r in rows)
        return failures / total if total else 0.0

    # ------------------------------------------------------------------
    # Recent anomalies
    # ------------------------------------------------------------------

    def _build_recent_anomalies(self, db: Session, tool_id: str) -> List[Dict[str, Any]]:
        from mcpgateway.db import UsageAnomaly  # pylint: disable=import-outside-toplevel

        cutoff = datetime.now(timezone.utc) - timedelta(hours=48)
        anomalies = (
            db.query(UsageAnomaly)
            .filter(
                UsageAnomaly.tool_id == tool_id,
                UsageAnomaly.detected_at >= cutoff,
            )
            .order_by(UsageAnomaly.detected_at.desc())
            .all()
        )

        return [
            {
                "type": a.anomaly_type,
                "severity": a.severity,
                "description": a.description,
                "detected_at": a.detected_at.isoformat(),
                "resolved": a.resolved_at is not None,
            }
            for a in anomalies
        ]

    # ------------------------------------------------------------------
    # Improvement suggestions (Section 4)
    # ------------------------------------------------------------------

    def generate_suggestions(self, dashboard: Dict[str, Any]) -> List[Dict[str, Any]]:
        """Generate improvement suggestions based on dashboard metrics."""
        suggestions: List[Dict[str, Any]] = []
        overview = dashboard.get("overview", {})
        quality = dashboard.get("quality_signals", {})
        retention = dashboard.get("retention", {})

        success_rate = overview.get("success_rate", 1.0)
        avg_latency_ms = overview.get("avg_latency_ms", 0)
        error_trend = quality.get("error_trend", "stable")
        retention_1d = retention.get("1d", 1.0)

        if success_rate < 0.95:
            suggestions.append({
                "priority": "high",
                "category": "reliability",
                "suggestion": "Consider adding input validation to reduce errors",
                "metric": f"Success rate: {success_rate:.1%}",
            })

        if avg_latency_ms > 5000:
            suggestions.append({
                "priority": "high",
                "category": "performance",
                "suggestion": "Optimize performance or add caching",
                "metric": f"Avg latency: {avg_latency_ms:.0f}ms",
            })

        if error_trend == "degrading":
            suggestions.append({
                "priority": "high",
                "category": "stability",
                "suggestion": "Error rate increasing - review recent changes",
                "metric": f"Error trend: {error_trend}",
            })

        if retention_1d < 0.20 and overview.get("invocations", 0) > 10:
            suggestions.append({
                "priority": "medium",
                "category": "adoption",
                "suggestion": "Low user retention - improve documentation or UX",
                "metric": f"1-day retention: {retention_1d:.1%}",
            })

        # Category benchmark suggestions
        benchmarks = dashboard.get("category_benchmarks")
        if benchmarks:
            if benchmarks.get("tool_success_rate", 1) < benchmarks.get("category_avg_success_rate", 0) * 0.9:
                suggestions.append({
                    "priority": "medium",
                    "category": "reliability",
                    "suggestion": "Success rate below category average - investigate error patterns",
                    "metric": (
                        f"Tool: {benchmarks['tool_success_rate']:.1%} vs "
                        f"Category: {benchmarks['category_avg_success_rate']:.1%}"
                    ),
                })

            if benchmarks.get("tool_latency_ms", 0) > benchmarks.get("category_avg_latency_ms", 0) * 1.5:
                suggestions.append({
                    "priority": "medium",
                    "category": "performance",
                    "suggestion": "Latency significantly above category average",
                    "metric": (
                        f"Tool: {benchmarks['tool_latency_ms']:.0f}ms vs "
                        f"Category: {benchmarks['category_avg_latency_ms']:.0f}ms"
                    ),
                })

        return suggestions


# Singleton
_dashboard_service: Optional[DashboardService] = None


def get_dashboard_service() -> DashboardService:
    """Get the singleton DashboardService instance."""
    global _dashboard_service
    if _dashboard_service is None:
        _dashboard_service = DashboardService()
    return _dashboard_service
