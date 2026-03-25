# -*- coding: utf-8 -*-
"""Semantic replacement finder service.

Discovers candidate replacement tools for a deprecated tool using two strategies:
1. Explicit replacements declared in the deprecation record (always included first).
2. Semantic similarity via SemanticSearchService (embedding cosine similarity).

For each candidate the input_schema properties are compared to estimate parameter
compatibility, producing a ``compatibility_score`` in [0, 1].
"""

import logging
from typing import Any, Dict, List, Optional, Set

from sqlalchemy import select
from sqlalchemy.orm import Session

from mcpgateway.db import Tool
from mcpgateway.schemas import ReplacementCandidate

logger = logging.getLogger(__name__)


class SemanticReplacementService:
    """Finds replacement tools for a deprecated tool using embeddings and schema comparison.

    Two-stage pipeline:
    1. Explicit replacements are fetched directly from the DB (compatibility_score=1.0).
    2. Semantic search finds additional candidates ordered by cosine similarity; each is
       scored by comparing its input_schema properties against the deprecated tool's schema.

    Examples:
        >>> svc = SemanticReplacementService()
        >>> isinstance(svc, SemanticReplacementService)
        True
    """

    async def find_replacements(
        self,
        db: Session,
        deprecated_tool: Tool,
        explicit_replacement_ids: Optional[List[str]] = None,
        top_k: int = 10,
    ) -> List[ReplacementCandidate]:
        """Return ranked replacement candidates for a deprecated tool.

        Args:
            db: Active SQLAlchemy session.
            deprecated_tool: The tool being deprecated.
            explicit_replacement_ids: IDs of explicitly declared replacement tools.
            top_k: Maximum number of semantic candidates to return (in addition to explicit ones).

        Returns:
            List of ReplacementCandidate sorted by compatibility_score DESC.

        Examples:
            >>> import asyncio
            >>> svc = SemanticReplacementService()
            >>> # asyncio.run(svc.find_replacements(db, tool))
            True
        """
        seen_ids: Set[str] = {deprecated_tool.id}
        candidates: List[ReplacementCandidate] = []

        # --- Explicit replacements ---
        for tool_id in (explicit_replacement_ids or []):
            if tool_id in seen_ids:
                continue
            seen_ids.add(tool_id)
            tool = db.get(Tool, tool_id)
            if tool is None:
                logger.warning("Explicit replacement tool '%s' not found; skipping", tool_id)
                continue
            compat = self._analyze_compatibility(deprecated_tool, tool)
            candidates.append(
                ReplacementCandidate(
                    tool_id=tool.id,
                    tool_name=tool.name,
                    description=tool.description,
                    similarity_score=1.0,
                    compatibility_score=compat["score"],
                    source="explicit",
                    parameter_mapping=compat["parameter_mapping"],
                    missing_features=compat["missing_features"],
                )
            )

        # --- Semantic search ---
        query_text = deprecated_tool.description or deprecated_tool.name
        if query_text:
            try:
                from mcpgateway.services.semantic_search_service import get_semantic_search_service  # pylint: disable=import-outside-toplevel

                results = await get_semantic_search_service().search_tools(query_text, db=db, limit=top_k)
                for result in results:
                    # Resolve tool_id from name
                    row = db.execute(select(Tool).where(Tool.name == result.tool_name)).scalar_one_or_none()
                    if row is None or row.id in seen_ids:
                        continue
                    seen_ids.add(row.id)
                    compat = self._analyze_compatibility(deprecated_tool, row)
                    candidates.append(
                        ReplacementCandidate(
                            tool_id=row.id,
                            tool_name=row.name,
                            description=row.description,
                            similarity_score=result.similarity_score,
                            compatibility_score=compat["score"],
                            source="semantic",
                            parameter_mapping=compat["parameter_mapping"],
                            missing_features=compat["missing_features"],
                        )
                    )
            except Exception as exc:
                logger.warning("Semantic replacement search failed: %s", exc)

        candidates.sort(key=lambda c: -c.compatibility_score)
        return candidates

    def _analyze_compatibility(self, old_tool: Tool, new_tool: Tool) -> Dict[str, Any]:
        """Compare input_schema properties between two tools.

        Calculates coverage as the fraction of old parameters present (by name)
        in the new tool's input_schema. Direct name matches are mapped 1-to-1;
        missing parameters are flagged.

        Args:
            old_tool: The deprecated tool.
            new_tool: The candidate replacement tool.

        Returns:
            Dict with keys ``score`` (float), ``parameter_mapping`` (dict), and
            ``missing_features`` (list).

        Examples:
            >>> svc = SemanticReplacementService()
            >>> old = type("T", (), {"input_schema": {"properties": {"a": {}, "b": {}}}})()
            >>> new = type("T", (), {"input_schema": {"properties": {"a": {}, "c": {}}}})()
            >>> result = svc._analyze_compatibility(old, new)
            >>> result["score"]
            0.5
            >>> result["missing_features"]
            ['b']
        """
        old_schema = old_tool.input_schema or {}
        new_schema = new_tool.input_schema or {}

        old_params: Set[str] = set((old_schema.get("properties") or {}).keys())
        new_params: Set[str] = set((new_schema.get("properties") or {}).keys())

        if not old_params:
            return {"score": 1.0, "parameter_mapping": {}, "missing_features": []}

        direct_matches = old_params & new_params
        missing = list(old_params - new_params)
        coverage = len(direct_matches) / len(old_params)

        return {
            "score": round(coverage, 4),
            "parameter_mapping": {p: p for p in direct_matches},
            "missing_features": missing,
        }


_service: Optional[SemanticReplacementService] = None


def get_semantic_replacement_service() -> SemanticReplacementService:
    """Return the singleton SemanticReplacementService instance.

    Returns:
        SemanticReplacementService singleton.

    Examples:
        >>> a = get_semantic_replacement_service()
        >>> b = get_semantic_replacement_service()
        >>> a is b
        True
    """
    global _service
    if _service is None:
        _service = SemanticReplacementService()
    return _service
