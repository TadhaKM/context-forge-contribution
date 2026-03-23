# -*- coding: utf-8 -*-
"""Deprecation impact analysis service.

Queries ToolMetric records for a given tool to determine:
- How many times it was invoked in the last 30 days.
- How many distinct users (tracked via ToolMetric.user_id) have used it.
- A risk level derived from invocation volume and user count.

SemanticReplacementService is called to populate the list of recommended
replacements included in the impact report.
"""

import logging
from datetime import datetime, timedelta, timezone
from typing import List, Optional

from sqlalchemy import distinct, func, select
from sqlalchemy.orm import Session

from mcpgateway.db import Tool, ToolMetric
from mcpgateway.schemas import DeprecationImpact, ReplacementCandidate

logger = logging.getLogger(__name__)

_LOOKBACK_DAYS = 30


class DeprecationImpactService:
    """Analyses the usage impact of deprecating a tool.

    Queries the last 30 days of ToolMetric records for the tool and produces
    an impact summary including invocation count, affected user count, risk
    level, and semantic replacement candidates.

    Examples:
        >>> svc = DeprecationImpactService()
        >>> isinstance(svc, DeprecationImpactService)
        True
    """

    async def analyze(self, db: Session, tool_id: str) -> DeprecationImpact:
        """Produce an impact report for deprecating the specified tool.

        Args:
            db: Active SQLAlchemy session.
            tool_id: ID of the tool to analyse.

        Returns:
            DeprecationImpact with invocation counts, affected users, risk
            level, and recommended replacement candidates.

        Raises:
            ValueError: If the tool does not exist.

        Examples:
            >>> import asyncio
            >>> svc = DeprecationImpactService()
            >>> # asyncio.run(svc.analyze(db, "tool-id"))
            True
        """
        tool = db.get(Tool, tool_id)
        if tool is None:
            raise ValueError(f"Tool '{tool_id}' not found")

        since = datetime.now(timezone.utc) - timedelta(days=_LOOKBACK_DAYS)

        # Invocation count
        invocations: int = db.execute(
            select(func.count(ToolMetric.id)).where(  # pylint: disable=not-callable
                ToolMetric.tool_id == tool_id,
                ToolMetric.timestamp >= since,
            )
        ).scalar_one()

        # Affected users (distinct non-null user_ids)
        user_rows = db.execute(
            select(distinct(ToolMetric.user_id)).where(
                ToolMetric.tool_id == tool_id,
                ToolMetric.timestamp >= since,
                ToolMetric.user_id.isnot(None),
            )
        ).scalars().all()
        affected_users: List[str] = [u for u in user_rows if u]

        risk_level = self._calculate_risk(invocations, len(affected_users))

        # Replacement candidates
        replacements: List[ReplacementCandidate] = []
        try:
            from mcpgateway.services.semantic_replacement_service import get_semantic_replacement_service  # pylint: disable=import-outside-toplevel

            replacements = await get_semantic_replacement_service().find_replacements(db, tool, top_k=5)
        except Exception as exc:
            logger.warning("Failed to fetch replacement candidates for impact analysis: %s", exc)

        return DeprecationImpact(
            tool_id=tool.id,
            tool_name=tool.name,
            invocations_last_30d=invocations,
            affected_user_count=len(affected_users),
            affected_users=affected_users,
            risk_level=risk_level,
            recommended_replacements=replacements,
        )

    @staticmethod
    def _calculate_risk(invocations: int, user_count: int) -> str:
        """Derive a risk label from invocation volume and unique user count.

        Args:
            invocations: Total invocations in the lookback window.
            user_count: Number of distinct users.

        Returns:
            "high", "medium", or "low".

        Examples:
            >>> DeprecationImpactService._calculate_risk(200, 5)
            'high'
            >>> DeprecationImpactService._calculate_risk(50, 3)
            'medium'
            >>> DeprecationImpactService._calculate_risk(5, 1)
            'low'
        """
        if invocations > 100 or user_count > 10:
            return "high"
        if invocations > 10:
            return "medium"
        return "low"


_service: Optional[DeprecationImpactService] = None


def get_deprecation_impact_service() -> DeprecationImpactService:
    """Return the singleton DeprecationImpactService instance.

    Returns:
        DeprecationImpactService singleton.

    Examples:
        >>> a = get_deprecation_impact_service()
        >>> b = get_deprecation_impact_service()
        >>> a is b
        True
    """
    global _service
    if _service is None:
        _service = DeprecationImpactService()
    return _service
