# -*- coding: utf-8 -*-
"""Search Ranking Scorer — computes composite tool ranking scores.

Reads analytics and quality signals to compute a weighted composite score
(0-1) for each tool and persists the result in ``tool_ranking_scores``.
A background task recomputes all tools on a configurable interval
(default: every 15 minutes).

Score components
----------------
+----------------+--------+----------------------------------------------------+
| Component      | Weight | Formula                                            |
+================+========+====================================================+
| popularity     | 25 %   | log10(1 + invocations_30d) / 5, capped at 1        |
| success_rate   | 20 %   | success_rate (already 0-1)                         |
| latency        | 15 %   | max(0, 1 - p95_ms / 5000), lower is better        |
| recency        | 15 %   | exp(-days_inactive / 30), 0 days = 1, 30 days ≈ 0.37 |
| trend          | 15 %   | 7d count / expected_7d (from 30d baseline), cap 1 |
| rating         | 10 %   | 0.5 default (explicit rating system not yet built) |
+----------------+--------+----------------------------------------------------+

Copyright 2025
SPDX-License-Identifier: Apache-2.0
"""

import asyncio
import logging
import math
from datetime import datetime, timezone
from typing import Any, Dict, List, Optional

from sqlalchemy import select
from sqlalchemy.dialects.postgresql import insert as pg_insert
from sqlalchemy.dialects.sqlite import insert as sqlite_insert
from sqlalchemy.exc import SQLAlchemyError

from mcpgateway.config import settings
from mcpgateway.db import Tool, ToolRankingScore, fresh_db_session
from mcpgateway.services.analytics_query_service import get_analytics_query_service
from mcpgateway.services.quality_signals_service import get_quality_signals_service

logger = logging.getLogger(__name__)

# Default weights (must sum to 1.0)
_DEFAULT_WEIGHTS: Dict[str, float] = {
    "popularity": 0.25,
    "success_rate": 0.20,
    "latency": 0.15,
    "recency": 0.15,
    "trend": 0.15,
    "rating": 0.10,
}

# Latency at which the score bottoms out at 0.0 (milliseconds)
_LATENCY_CEILING_MS = 5000.0

# Recency half-life (days) — score = exp(-days / half_life)
_RECENCY_HALF_LIFE_DAYS = 30.0

# Default rating until an explicit user-rating system exists
_DEFAULT_RATING = 0.5

# Background task handle
_ranking_task: Optional[asyncio.Task] = None


# ---------------------------------------------------------------------------
# Component score helpers
# ---------------------------------------------------------------------------


def _popularity_score(total_invocations: int) -> float:
    """Logarithmic popularity score to prevent high-volume tools from dominating.

    Args:
        total_invocations: Total invocations in the 30-day window.

    Returns:
        float in [0.0, 1.0].
    """
    return min(1.0, math.log10(1 + total_invocations) / 5.0)


def _success_rate_score(success_rate: float) -> float:
    """Pass-through of success_rate which is already normalised.

    Args:
        success_rate: Fraction of successful invocations (0-1).

    Returns:
        float in [0.0, 1.0].
    """
    return max(0.0, min(1.0, success_rate))


def _latency_score(p95_latency_ms: Optional[float]) -> float:
    """Inverse-normalised latency — lower latency yields a higher score.

    Args:
        p95_latency_ms: 95th-percentile latency in milliseconds, or None.

    Returns:
        float in [0.0, 1.0]. Returns 0.5 when no data is available.
    """
    if p95_latency_ms is None:
        return 0.5  # neutral score when no data
    return max(0.0, 1.0 - p95_latency_ms / _LATENCY_CEILING_MS)


def _recency_score(days_inactive: Optional[float]) -> float:
    """Exponential decay based on days since the last invocation.

    Args:
        days_inactive: Days since the most recent invocation, or None.

    Returns:
        float in [0.0, 1.0]. Returns 0.0 for tools never invoked.
    """
    if days_inactive is None:
        return 0.0  # never invoked
    return math.exp(-days_inactive / _RECENCY_HALF_LIFE_DAYS)


def _trend_score(count_7d: int, count_30d: int) -> float:
    """Ratio of recent 7-day usage to the expected 7-day baseline from 30d data.

    A tool growing faster than its historical average scores above 1 (capped at
    1.0); a declining tool scores proportionally lower.

    Args:
        count_7d: Invocation count in the last 7 days.
        count_30d: Invocation count in the last 30 days (includes the 7d).

    Returns:
        float in [0.0, 1.0].
    """
    expected = count_30d * 7.0 / 30.0
    if expected == 0:
        return 0.5 if count_7d > 0 else 0.0
    return min(1.0, count_7d / expected)


# ---------------------------------------------------------------------------
# Scorer
# ---------------------------------------------------------------------------


class SearchRankingScorer:
    """Compute and persist composite ranking scores for all enabled tools.

    Scores are written into the ``tool_ranking_scores`` table. On each run
    all enabled tools are scored; tools not seen in metrics get neutral
    component scores and a low composite.

    Args:
        weights: Optional override for the six component weights. Must sum to 1.0.
    """

    def __init__(self, weights: Optional[Dict[str, float]] = None) -> None:
        self._weights = weights or dict(_DEFAULT_WEIGHTS)
        self._is_postgresql = settings.database_url.startswith("postgresql")
        self._analytics = get_analytics_query_service()
        self._quality = get_quality_signals_service()

    # ------------------------------------------------------------------
    # Public API
    # ------------------------------------------------------------------

    def compute_ranking_score(self, tool_id: str) -> Dict[str, Any]:
        """Compute and persist the ranking score for a single tool.

        Args:
            tool_id: The tool's UUID.

        Returns:
            Dict with composite_score and all component scores.
        """
        # Fetch metrics for two windows (30d for baseline, 7d for trend)
        metrics_30d = self._analytics.get_tool_metrics(tool_id, "30d")
        metrics_7d = self._analytics.get_tool_metrics(tool_id, "7d")

        # Fetch quality signals (provides days_inactive, error_trend)
        try:
            quality = self._quality.compute_quality_signals(tool_id)
        except Exception:
            logger.warning("Quality signals unavailable for tool %s — using defaults", tool_id)
            quality = {"days_since_last_invocation": None}

        # Compute each component
        popularity = _popularity_score(metrics_30d.get("total_invocations", 0))
        success = _success_rate_score(metrics_30d.get("success_rate", 0.5))
        latency = _latency_score(metrics_30d.get("p95_latency_ms"))
        recency = _recency_score(quality.get("days_since_last_invocation"))
        trend = _trend_score(
            metrics_7d.get("total_invocations", 0),
            metrics_30d.get("total_invocations", 0),
        )
        rating = _DEFAULT_RATING

        composite = (
            self._weights["popularity"] * popularity
            + self._weights["success_rate"] * success
            + self._weights["latency"] * latency
            + self._weights["recency"] * recency
            + self._weights["trend"] * trend
            + self._weights["rating"] * rating
        )
        composite = round(min(1.0, max(0.0, composite)), 6)

        result: Dict[str, Any] = {
            "tool_id": tool_id,
            "composite_score": composite,
            "popularity_score": round(popularity, 6),
            "success_rate_score": round(success, 6),
            "latency_score": round(latency, 6),
            "recency_score": round(recency, 6),
            "trend_score": round(trend, 6),
            "rating_score": round(rating, 6),
            "popularity_weight": self._weights["popularity"],
            "success_rate_weight": self._weights["success_rate"],
            "latency_weight": self._weights["latency"],
            "recency_weight": self._weights["recency"],
            "trend_weight": self._weights["trend"],
            "rating_weight": self._weights["rating"],
            "computed_at": datetime.now(timezone.utc),
        }

        self._upsert_score(result)
        return result

    def recompute_all_tools(self) -> int:
        """Recompute ranking scores for every enabled tool.

        Returns:
            Number of tools successfully scored.
        """
        tool_ids = self._list_enabled_tool_ids()
        scored = 0

        for tool_id in tool_ids:
            try:
                self.compute_ranking_score(tool_id)
                scored += 1
            except Exception:
                logger.exception("Failed to compute ranking score for tool %s", tool_id)

        logger.info("SearchRankingScorer: scored %d / %d tools", scored, len(tool_ids))
        return scored

    # ------------------------------------------------------------------
    # Private helpers
    # ------------------------------------------------------------------

    def _list_enabled_tool_ids(self) -> List[str]:
        """Return IDs of all enabled tools.

        Returns:
            List of tool UUID strings.
        """
        with fresh_db_session() as db:
            rows = db.execute(
                select(Tool.id).where(Tool.enabled.is_(True))
            ).all()
        return [str(r[0]) for r in rows]

    def _upsert_score(self, data: Dict[str, Any]) -> None:
        """Upsert a ranking score row using dialect-appropriate INSERT … ON CONFLICT.

        Args:
            data: Dict containing all columns for ``tool_ranking_scores``.
        """
        values = {k: v for k, v in data.items()}

        with fresh_db_session() as db:
            dialect = db.bind.dialect.name if db.bind else "sqlite"

            try:
                if dialect == "postgresql":
                    stmt = pg_insert(ToolRankingScore).values(**values)
                    update_cols = {k: stmt.excluded[k] for k in values if k != "tool_id"}
                    stmt = stmt.on_conflict_do_update(
                        index_elements=["tool_id"],
                        set_=update_cols,
                    )
                    db.execute(stmt)
                else:
                    # SQLite
                    stmt = sqlite_insert(ToolRankingScore).values(**values)
                    update_cols = {k: stmt.excluded[k] for k in values if k != "tool_id"}
                    stmt = stmt.on_conflict_do_update(
                        index_elements=["tool_id"],
                        set_=update_cols,
                    )
                    db.execute(stmt)

            except SQLAlchemyError:
                logger.exception("Failed to upsert ranking score for tool %s", data.get("tool_id"))
                raise


# ---------------------------------------------------------------------------
# Background task
# ---------------------------------------------------------------------------


async def start_ranking_background_task(interval_minutes: int = 15) -> asyncio.Task:
    """Launch the periodic ranking recomputation loop.

    Performs an immediate warm-up pass on startup, then recomputes every
    ``interval_minutes`` minutes.

    Args:
        interval_minutes: Minutes between full recomputation runs.

    Returns:
        asyncio.Task: The running background task handle.
    """
    global _ranking_task  # noqa: PLW0603

    scorer = get_search_ranking_scorer()
    interval_seconds = interval_minutes * 60

    async def _loop() -> None:
        logger.info("SearchRankingScorer background task started (interval=%d min)", interval_minutes)
        while True:
            try:
                scored = scorer.recompute_all_tools()
                logger.debug("Ranking recompute complete: %d tools scored", scored)
            except Exception:
                logger.exception("Ranking recompute failed — will retry next cycle")
            await asyncio.sleep(interval_seconds)

    _ranking_task = asyncio.create_task(_loop())
    return _ranking_task


async def stop_ranking_background_task() -> None:
    """Cancel the running ranking background task if active."""
    global _ranking_task  # noqa: PLW0603
    if _ranking_task is not None:
        _ranking_task.cancel()
        try:
            await _ranking_task
        except asyncio.CancelledError:
            pass
        _ranking_task = None
        logger.info("SearchRankingScorer background task stopped")


# ---------------------------------------------------------------------------
# Singleton
# ---------------------------------------------------------------------------

_scorer: Optional[SearchRankingScorer] = None


def get_search_ranking_scorer() -> SearchRankingScorer:
    """Return the singleton SearchRankingScorer instance.

    Returns:
        SearchRankingScorer: Shared scorer instance.
    """
    global _scorer  # noqa: PLW0603
    if _scorer is None:
        _scorer = SearchRankingScorer()
    return _scorer
