# -*- coding: utf-8 -*-
"""Analytics Query Service for tool metrics, ranking scores, and system overview.

Provides read-only query methods consumed by the analytics API endpoints.
All DB access uses the synchronous ``fresh_db_session()`` context manager.

Copyright 2025
SPDX-License-Identifier: Apache-2.0
"""

import hashlib
import logging
from datetime import datetime, timedelta, timezone
from typing import Any, Dict, List, Optional

from sqlalchemy import desc, func, select
from sqlalchemy.orm import Session

from mcpgateway.config import settings
from mcpgateway.db import (
    SearchEvent,
    Tool,
    ToolMetric,
    ToolMetricsHourly,
    ToolRankingScore,
    ToolUsageEvent,
    fresh_db_session,
)

logger = logging.getLogger(__name__)

PERIOD_HOURS = {"24h": 24, "7d": 168, "30d": 720}


class AnalyticsQueryService:
    """Read-only service for querying analytics data."""

    # ------------------------------------------------------------------
    # Tool Metrics
    # ------------------------------------------------------------------

    def get_tool_metrics(self, tool_id: str, period: str = "7d") -> Dict[str, Any]:
        """Return aggregated metrics for a tool over the given period.

        Args:
            tool_id: The tool's UUID.
            period: One of ``24h``, ``7d``, ``30d``.

        Returns:
            Dict with invocation counts, latency percentiles, success rate, etc.
        """
        hours = PERIOD_HOURS.get(period, PERIOD_HOURS["7d"])
        cutoff = datetime.now(timezone.utc) - timedelta(hours=hours)

        with fresh_db_session() as db:
            # Try hourly rollup first
            result = self._metrics_from_hourly(db, tool_id, cutoff)
            if result is None:
                result = self._metrics_from_raw(db, tool_id, cutoff)

            # Supplement with ToolUsageEvent data for unique users/sessions
            usage_stats = self._usage_event_stats(db, tool_id, cutoff)
            result.update(usage_stats)
            result["tool_id"] = tool_id
            result["period"] = period

        return result

    def _metrics_from_hourly(self, db: Session, tool_id: str, cutoff: datetime) -> Optional[Dict[str, Any]]:
        stmt = (
            select(
                func.sum(ToolMetricsHourly.total_count).label("total"),
                func.sum(ToolMetricsHourly.success_count).label("success"),
                func.sum(ToolMetricsHourly.failure_count).label("failure"),
                func.avg(ToolMetricsHourly.avg_response_time).label("avg_rt"),
                func.avg(ToolMetricsHourly.p50_response_time).label("p50"),
                func.avg(ToolMetricsHourly.p95_response_time).label("p95"),
                func.avg(ToolMetricsHourly.p99_response_time).label("p99"),
            )
            .where(ToolMetricsHourly.tool_id == tool_id, ToolMetricsHourly.hour_start >= cutoff)
        )
        row = db.execute(stmt).one_or_none()
        if row is None or row.total is None or row.total == 0:
            return None

        total = int(row.total)
        success = int(row.success) if row.success else 0
        failure = int(row.failure) if row.failure else 0

        return {
            "total_invocations": total,
            "success_rate": round(success / total, 4) if total else 0.0,
            "error_count": failure,
            "p50_latency_ms": round(row.p50 * 1000, 2) if row.p50 else None,
            "p95_latency_ms": round(row.p95 * 1000, 2) if row.p95 else None,
            "p99_latency_ms": round(row.p99 * 1000, 2) if row.p99 else None,
        }

    def _metrics_from_raw(self, db: Session, tool_id: str, cutoff: datetime) -> Dict[str, Any]:
        stmt = (
            select(
                func.count(ToolMetric.id).label("total"),
                func.sum(func.cast(ToolMetric.is_success, db.bind.dialect.name != "sqlite" and "INTEGER" or None) if False else ToolMetric.is_success).label("success_sum"),
                func.avg(ToolMetric.response_time).label("avg_rt"),
            )
            .where(ToolMetric.tool_id == tool_id, ToolMetric.timestamp >= cutoff)
        )
        row = db.execute(stmt).one()
        total = int(row.total) if row.total else 0
        success_sum = int(row.success_sum) if row.success_sum else 0
        failure = total - success_sum

        # Percentiles from raw data (approximate via sorted response times)
        p50, p95, p99 = None, None, None
        if total > 0:
            rt_stmt = (
                select(ToolMetric.response_time)
                .where(ToolMetric.tool_id == tool_id, ToolMetric.timestamp >= cutoff)
                .order_by(ToolMetric.response_time)
            )
            rts = [r[0] for r in db.execute(rt_stmt).all()]
            if rts:
                p50 = rts[int(len(rts) * 0.50)] * 1000
                p95 = rts[min(int(len(rts) * 0.95), len(rts) - 1)] * 1000
                p99 = rts[min(int(len(rts) * 0.99), len(rts) - 1)] * 1000

        return {
            "total_invocations": total,
            "success_rate": round(success_sum / total, 4) if total else 0.0,
            "error_count": failure,
            "p50_latency_ms": round(p50, 2) if p50 is not None else None,
            "p95_latency_ms": round(p95, 2) if p95 is not None else None,
            "p99_latency_ms": round(p99, 2) if p99 is not None else None,
        }

    def _usage_event_stats(self, db: Session, tool_id: str, cutoff: datetime) -> Dict[str, Any]:
        stmt = (
            select(
                func.count(func.distinct(ToolUsageEvent.user_email)).label("unique_users"),
                func.count(func.distinct(ToolUsageEvent.session_id)).label("unique_sessions"),
            )
            .where(ToolUsageEvent.tool_id == tool_id, ToolUsageEvent.timestamp >= cutoff)
        )
        row = db.execute(stmt).one_or_none()
        unique_users = int(row.unique_users) if row and row.unique_users else 0
        unique_sessions = int(row.unique_sessions) if row and row.unique_sessions else 0

        # Repeat rate: fraction of users who used the tool more than once
        repeat_rate = 0.0
        if unique_users > 0:
            repeat_stmt = (
                select(func.count()).select_from(
                    select(ToolUsageEvent.user_email)
                    .where(ToolUsageEvent.tool_id == tool_id, ToolUsageEvent.timestamp >= cutoff)
                    .group_by(ToolUsageEvent.user_email)
                    .having(func.count(ToolUsageEvent.id) > 1)
                    .subquery()
                )
            )
            repeat_count = db.execute(repeat_stmt).scalar() or 0
            repeat_rate = round(repeat_count / unique_users, 4)

        return {
            "unique_users": unique_users,
            "unique_sessions": unique_sessions,
            "repeat_rate": repeat_rate,
        }

    # ------------------------------------------------------------------
    # Tool Ranking
    # ------------------------------------------------------------------

    def get_tool_ranking(self, tool_id: str) -> Optional[Dict[str, Any]]:
        """Return detailed ranking breakdown for a tool.

        Args:
            tool_id: The tool's UUID.

        Returns:
            Dict with composite score, component scores, weights, ranks, or None.
        """
        with fresh_db_session() as db:
            ranking = db.execute(
                select(ToolRankingScore).where(ToolRankingScore.tool_id == tool_id)
            ).scalar_one_or_none()

            if ranking is None:
                return None

            # Compute global rank
            global_rank_stmt = (
                select(func.count(ToolRankingScore.id))
                .where(ToolRankingScore.composite_score > ranking.composite_score)
            )
            global_rank = (db.execute(global_rank_stmt).scalar() or 0) + 1

            # Compute category rank
            category_rank = None
            if ranking.category:
                cat_rank_stmt = (
                    select(func.count(ToolRankingScore.id))
                    .where(
                        ToolRankingScore.category == ranking.category,
                        ToolRankingScore.composite_score > ranking.composite_score,
                    )
                )
                category_rank = (db.execute(cat_rank_stmt).scalar() or 0) + 1

            return {
                "tool_id": tool_id,
                "composite_score": round(ranking.composite_score, 4),
                "global_rank": global_rank,
                "category_rank": category_rank,
                "category": ranking.category,
                "component_scores": {
                    "popularity": {
                        "score": round(ranking.popularity_score, 4),
                        "weight": ranking.popularity_weight,
                        "weighted": round(ranking.popularity_score * ranking.popularity_weight, 4),
                    },
                    "success_rate": {
                        "score": round(ranking.success_rate_score, 4),
                        "weight": ranking.success_rate_weight,
                        "weighted": round(ranking.success_rate_score * ranking.success_rate_weight, 4),
                    },
                    "latency": {
                        "score": round(ranking.latency_score, 4),
                        "weight": ranking.latency_weight,
                        "weighted": round(ranking.latency_score * ranking.latency_weight, 4),
                    },
                    "recency": {
                        "score": round(ranking.recency_score, 4),
                        "weight": ranking.recency_weight,
                        "weighted": round(ranking.recency_score * ranking.recency_weight, 4),
                    },
                    "trend": {
                        "score": round(ranking.trend_score, 4),
                        "weight": ranking.trend_weight,
                        "weighted": round(ranking.trend_score * ranking.trend_weight, 4),
                    },
                    "rating": {
                        "score": round(ranking.rating_score, 4),
                        "weight": ranking.rating_weight,
                        "weighted": round(ranking.rating_score * ranking.rating_weight, 4),
                    },
                },
                "computed_at": ranking.computed_at.isoformat() if ranking.computed_at else None,
            }

    # ------------------------------------------------------------------
    # System Overview
    # ------------------------------------------------------------------

    def get_system_overview(self, period: str = "7d") -> Dict[str, Any]:
        """Return system-wide analytics overview.

        Args:
            period: One of ``24h``, ``7d``, ``30d``.

        Returns:
            Dict with aggregated system metrics.
        """
        hours = PERIOD_HOURS.get(period, PERIOD_HOURS["7d"])
        cutoff = datetime.now(timezone.utc) - timedelta(hours=hours)

        with fresh_db_session() as db:
            # Aggregated metrics from hourly rollup
            agg = self._system_agg_hourly(db, cutoff)
            if agg is None:
                agg = self._system_agg_raw(db, cutoff)

            # Top tools by invocation count
            top_tools = self._top_tools(db, cutoff, limit=10)

            # Trending tools via TrendingService
            trending_tools = self._trending_tools(db, period, limit=10)

        overview = {
            "period": period,
            "total_invocations": agg.get("total_invocations", 0),
            "total_errors": agg.get("total_errors", 0),
            "overall_success_rate": agg.get("overall_success_rate", 0.0),
            "active_tools_count": agg.get("active_tools_count", 0),
            "avg_p50_latency_ms": agg.get("avg_p50_latency_ms"),
            "avg_p95_latency_ms": agg.get("avg_p95_latency_ms"),
            "top_tools": top_tools,
            "trending_tools": trending_tools,
        }
        return overview

    def _system_agg_hourly(self, db: Session, cutoff: datetime) -> Optional[Dict[str, Any]]:
        stmt = (
            select(
                func.sum(ToolMetricsHourly.total_count).label("total"),
                func.sum(ToolMetricsHourly.failure_count).label("failures"),
                func.sum(ToolMetricsHourly.success_count).label("success"),
                func.count(func.distinct(ToolMetricsHourly.tool_id)).label("active_tools"),
                func.avg(ToolMetricsHourly.p50_response_time).label("p50"),
                func.avg(ToolMetricsHourly.p95_response_time).label("p95"),
            )
            .where(ToolMetricsHourly.hour_start >= cutoff)
        )
        row = db.execute(stmt).one_or_none()
        if row is None or row.total is None or row.total == 0:
            return None

        total = int(row.total)
        success = int(row.success) if row.success else 0
        failures = int(row.failures) if row.failures else 0

        return {
            "total_invocations": total,
            "total_errors": failures,
            "overall_success_rate": round(success / total, 4) if total else 0.0,
            "active_tools_count": int(row.active_tools) if row.active_tools else 0,
            "avg_p50_latency_ms": round(row.p50 * 1000, 2) if row.p50 else None,
            "avg_p95_latency_ms": round(row.p95 * 1000, 2) if row.p95 else None,
        }

    def _system_agg_raw(self, db: Session, cutoff: datetime) -> Dict[str, Any]:
        stmt = (
            select(
                func.count(ToolMetric.id).label("total"),
                func.count(func.distinct(ToolMetric.tool_id)).label("active_tools"),
                func.avg(ToolMetric.response_time).label("avg_rt"),
            )
            .where(ToolMetric.timestamp >= cutoff)
        )
        row = db.execute(stmt).one()
        total = int(row.total) if row.total else 0
        active = int(row.active_tools) if row.active_tools else 0

        # Count failures
        fail_stmt = (
            select(func.count(ToolMetric.id))
            .where(ToolMetric.timestamp >= cutoff, ToolMetric.is_success == False)  # noqa: E712
        )
        failures = db.execute(fail_stmt).scalar() or 0
        success = total - failures

        return {
            "total_invocations": total,
            "total_errors": failures,
            "overall_success_rate": round(success / total, 4) if total else 0.0,
            "active_tools_count": active,
            "avg_p50_latency_ms": round(row.avg_rt * 1000, 2) if row.avg_rt else None,
            "avg_p95_latency_ms": None,
        }

    def _top_tools(self, db: Session, cutoff: datetime, limit: int = 10) -> List[Dict[str, Any]]:
        # Prefer hourly rollup
        stmt = (
            select(
                ToolMetricsHourly.tool_id,
                ToolMetricsHourly.tool_name,
                func.sum(ToolMetricsHourly.total_count).label("count"),
            )
            .where(ToolMetricsHourly.hour_start >= cutoff, ToolMetricsHourly.tool_id.isnot(None))
            .group_by(ToolMetricsHourly.tool_id, ToolMetricsHourly.tool_name)
            .order_by(desc("count"))
            .limit(limit)
        )
        rows = db.execute(stmt).all()
        if rows:
            return [{"tool_id": r.tool_id, "tool_name": r.tool_name, "invocation_count": int(r.count)} for r in rows]

        # Fallback to raw
        stmt = (
            select(
                ToolMetric.tool_id,
                func.count(ToolMetric.id).label("count"),
            )
            .where(ToolMetric.timestamp >= cutoff)
            .group_by(ToolMetric.tool_id)
            .order_by(desc("count"))
            .limit(limit)
        )
        rows = db.execute(stmt).all()
        return [{"tool_id": r.tool_id, "tool_name": r.tool_id, "invocation_count": int(r.count)} for r in rows]

    def _trending_tools(self, db: Session, period: str, limit: int = 10) -> List[Dict[str, Any]]:
        """Get trending tools using TrendingCalculationEngine."""
        try:
            from mcpgateway.services.trending_service import TrendingCalculationEngine

            window_map = {"24h": "24h", "7d": "7d", "30d": "30d"}
            window = window_map.get(period, "7d")
            engine = TrendingCalculationEngine(db)
            response = engine.calculate_trending(window=window, limit=limit)
            return [
                {
                    "tool_id": t.tool_id,
                    "tool_name": t.tool_name,
                    "trending_score": t.trending_score,
                    "growth_percentage": t.growth_percentage,
                }
                for t in response.tools
            ]
        except Exception as e:
            logger.warning(f"Failed to compute trending tools: {e}")
            return []

    # ------------------------------------------------------------------
    # Search Ranking Integration
    # ------------------------------------------------------------------

    def get_ranking_scores_for_tools(self, tool_ids: List[str]) -> Dict[str, float]:
        """Batch fetch composite scores for a list of tool IDs.

        Args:
            tool_ids: List of tool UUIDs.

        Returns:
            Dict mapping tool_id → composite_score (missing tools get 0.0).
        """
        if not tool_ids:
            return {}

        with fresh_db_session() as db:
            stmt = (
                select(ToolRankingScore.tool_id, ToolRankingScore.composite_score)
                .where(ToolRankingScore.tool_id.in_(tool_ids))
            )
            rows = db.execute(stmt).all()

        return {r.tool_id: r.composite_score for r in rows}

    # ------------------------------------------------------------------
    # A/B Testing: deterministic user assignment
    # ------------------------------------------------------------------

    @staticmethod
    def is_user_in_analytics_cohort(user_email: Optional[str]) -> bool:
        """Determine if a user should receive analytics-ranked results.

        Uses a deterministic hash so the same user always gets the same
        experience within a rollout window.

        Args:
            user_email: User's email (None → baseline cohort).

        Returns:
            True if user should receive analytics-ranked results.
        """
        if not settings.analytics_ranking_enabled:
            return False

        rollout = settings.analytics_ranking_rollout_percentage
        if rollout >= 100:
            return True
        if rollout <= 0:
            return False

        if not user_email:
            return False

        digest = hashlib.md5(user_email.encode()).hexdigest()  # noqa: S324
        bucket = int(digest[:8], 16) % 100
        return bucket < rollout

    # ------------------------------------------------------------------
    # Search Event Logging
    # ------------------------------------------------------------------

    def log_search_event(
        self,
        query: str,
        user_email: Optional[str],
        ranking_method: str,
        result_count: int,
    ) -> None:
        """Persist a search event for A/B analysis.

        Args:
            query: The search query.
            user_email: User who performed the search.
            ranking_method: ``analytics`` or ``baseline``.
            result_count: Number of results returned.
        """
        try:
            with fresh_db_session() as db:
                event = SearchEvent(
                    query=query,
                    user_email=user_email,
                    ranking_method=ranking_method,
                    result_count=result_count,
                )
                db.add(event)
        except Exception as e:
            logger.warning(f"Failed to log search event: {e}")


# Singleton
_analytics_query_service: Optional[AnalyticsQueryService] = None


def get_analytics_query_service() -> AnalyticsQueryService:
    """Get or create the singleton AnalyticsQueryService."""
    global _analytics_query_service
    if _analytics_query_service is None:
        _analytics_query_service = AnalyticsQueryService()
    return _analytics_query_service
