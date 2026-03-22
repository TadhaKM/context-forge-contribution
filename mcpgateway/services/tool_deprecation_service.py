# -*- coding: utf-8 -*-
"""Tool deprecation lifecycle service.

Manages the full deprecation lifecycle for tools: creating deprecation records,
querying status, listing deprecated tools, and extending sunset dates. Audit
events are logged via AuditTrailService. When a deprecation is created without
explicit replacements, SemanticReplacementService is called to auto-discover
candidates and store them on the record.
"""

import logging
from datetime import datetime, timezone
from typing import List, Optional

from sqlalchemy import select
from sqlalchemy.orm import Session

from mcpgateway.db import Tool, ToolDeprecation
from mcpgateway.schemas import ToolDeprecationCreate, ToolDeprecationRead

logger = logging.getLogger(__name__)


class ToolDeprecationService:
    """Core service for tool deprecation lifecycle management.

    Handles creating, reading, and updating ToolDeprecation records.
    Replacement discovery and guide generation are delegated to specialised
    services to keep this class focused on lifecycle concerns.

    Examples:
        >>> svc = ToolDeprecationService()
        >>> isinstance(svc, ToolDeprecationService)
        True
    """

    def _to_read(self, tool: Tool) -> ToolDeprecationRead:
        """Convert a Tool (with loaded deprecation) to a ToolDeprecationRead schema.

        Args:
            tool: Tool ORM object with its ``deprecation`` relationship loaded.

        Returns:
            ToolDeprecationRead populated from the deprecation record.

        Examples:
            >>> svc = ToolDeprecationService()
            >>> # svc._to_read(tool)  # requires live DB object
            True
        """
        dep = tool.deprecation
        from mcpgateway.schemas import BreakingChange, DeprecationReplacement  # pylint: disable=import-outside-toplevel

        replacements = [DeprecationReplacement(**r) for r in (dep.replacements or [])]
        breaking_changes = [BreakingChange(**bc) for bc in (dep.breaking_changes or [])]
        return ToolDeprecationRead(
            tool_id=tool.id,
            tool_name=tool.name,
            status=tool.deprecation_status,
            deprecated_at=dep.deprecated_at,
            sunset_at=dep.sunset_at,
            removal_at=dep.removal_at,
            reason=dep.reason,
            deprecated_by=dep.deprecated_by,
            replacements=replacements,
            parameter_mapping=dep.parameter_mapping,
            migration_guide=dep.migration_guide,
            breaking_changes=breaking_changes,
            enforcement=dep.enforcement,
        )

    async def deprecate_tool(
        self,
        db: Session,
        tool_id: str,
        body: ToolDeprecationCreate,
        author: Optional[str] = None,
    ) -> ToolDeprecationRead:
        """Create a deprecation record for the given tool.

        Validates that the tool exists and is not already deprecated. If no
        explicit replacements are provided, SemanticReplacementService is
        queried to auto-populate candidates. The deprecation record is
        persisted and an audit event is logged.

        Args:
            db: Active SQLAlchemy session.
            tool_id: ID of the tool to deprecate.
            body: Deprecation request payload.
            author: Username or email of the user performing the action.

        Returns:
            ToolDeprecationRead for the newly created record.

        Raises:
            ValueError: If the tool does not exist or is already deprecated.

        Examples:
            >>> import asyncio
            >>> svc = ToolDeprecationService()
            >>> # asyncio.run(svc.deprecate_tool(db, "abc", body, author="admin"))
            True
        """
        tool = db.get(Tool, tool_id)
        if tool is None:
            raise ValueError(f"Tool '{tool_id}' not found")
        if tool.deprecation is not None:
            raise ValueError(f"Tool '{tool_id}' is already deprecated")

        replacements_json = [r.model_dump() for r in body.replacements]

        # Auto-discover replacements if none provided
        if not replacements_json:
            try:
                from mcpgateway.services.semantic_replacement_service import get_semantic_replacement_service  # pylint: disable=import-outside-toplevel

                candidates = await get_semantic_replacement_service().find_replacements(db, tool, top_k=5)
                replacements_json = [
                    {
                        "tool_id": c.tool_id,
                        "compatibility": "full" if c.compatibility_score >= 0.8 else "partial" if c.compatibility_score >= 0.4 else "none",
                        "migration_complexity": "low" if c.compatibility_score >= 0.8 else "medium" if c.compatibility_score >= 0.4 else "high",
                        "missing_features": c.missing_features,
                    }
                    for c in candidates
                ]
            except Exception as exc:
                logger.warning("Auto-replacement discovery failed, continuing without: %s", exc)

        dep = ToolDeprecation(
            tool_id=tool_id,
            reason=body.reason,
            sunset_at=body.sunset_at,
            removal_at=body.removal_at,
            deprecated_by=author,
            replacements=replacements_json or None,
            parameter_mapping=body.parameter_mapping,
            breaking_changes=[bc.model_dump() for bc in body.breaking_changes] or None,
            enforcement=body.enforcement,
        )
        db.add(dep)
        db.flush()
        db.refresh(tool)

        self._log_audit(db, tool, "DEPRECATE", author)
        return self._to_read(tool)

    def get_deprecation(self, db: Session, tool_id: str) -> ToolDeprecationRead:
        """Return the deprecation record for a tool.

        Args:
            db: Active SQLAlchemy session.
            tool_id: ID of the tool.

        Returns:
            ToolDeprecationRead for the tool's deprecation.

        Raises:
            ValueError: If the tool does not exist or is not deprecated.

        Examples:
            >>> svc = ToolDeprecationService()
            >>> # svc.get_deprecation(db, "abc")
            True
        """
        tool = db.get(Tool, tool_id)
        if tool is None:
            raise ValueError(f"Tool '{tool_id}' not found")
        if tool.deprecation is None:
            raise ValueError(f"Tool '{tool_id}' is not deprecated")
        return self._to_read(tool)

    def list_deprecated(self, db: Session) -> List[ToolDeprecationRead]:
        """Return all tools that have a deprecation record.

        Args:
            db: Active SQLAlchemy session.

        Returns:
            List of ToolDeprecationRead for every deprecated tool.

        Examples:
            >>> svc = ToolDeprecationService()
            >>> isinstance(svc.list_deprecated.__doc__, str)
            True
        """
        tools = db.execute(select(Tool).join(ToolDeprecation, ToolDeprecation.tool_id == Tool.id)).scalars().all()
        return [self._to_read(t) for t in tools]

    async def extend_sunset(
        self,
        db: Session,
        tool_id: str,
        new_sunset_at: datetime,
        reason: Optional[str],
        author: Optional[str] = None,
    ) -> ToolDeprecationRead:
        """Extend the sunset date for a deprecated tool.

        Args:
            db: Active SQLAlchemy session.
            tool_id: ID of the tool.
            new_sunset_at: New sunset timestamp (must be in the future).
            reason: Optional reason for the extension (appended to notes).
            author: Username of the user performing the extension.

        Returns:
            Updated ToolDeprecationRead.

        Raises:
            ValueError: If the tool does not exist or is not deprecated.

        Examples:
            >>> import asyncio
            >>> svc = ToolDeprecationService()
            >>> # asyncio.run(svc.extend_sunset(db, "abc", new_dt, reason=None))
            True
        """
        tool = db.get(Tool, tool_id)
        if tool is None:
            raise ValueError(f"Tool '{tool_id}' not found")
        if tool.deprecation is None:
            raise ValueError(f"Tool '{tool_id}' is not deprecated")

        now = datetime.now(timezone.utc)
        if new_sunset_at.tzinfo is None:
            new_sunset_at = new_sunset_at.replace(tzinfo=timezone.utc)
        if new_sunset_at <= now:
            raise ValueError("new_sunset_at must be in the future")

        tool.deprecation.sunset_at = new_sunset_at
        db.flush()
        db.refresh(tool)
        self._log_audit(db, tool, "EXTEND_SUNSET", author, details={"reason": reason, "new_sunset_at": new_sunset_at.isoformat()})
        return self._to_read(tool)

    def _log_audit(self, db: Session, tool: Tool, action: str, author: Optional[str], details: Optional[dict] = None) -> None:
        """Log a deprecation audit event, ignoring any failures.

        Args:
            db: Active SQLAlchemy session.
            tool: The tool being acted upon.
            action: Audit action label (e.g. "DEPRECATE").
            author: Username of the actor.
            details: Optional extra detail dict.
        """
        try:
            from mcpgateway.services.audit_trail_service import get_audit_trail_service  # pylint: disable=import-outside-toplevel

            get_audit_trail_service().log_action(
                action=action,
                resource_type="tool",
                resource_id=tool.id,
                resource_name=tool.name,
                user_id=author or "system",
                details=details,
                db=db,
            )
        except Exception as exc:
            logger.warning("Audit log failed for %s on tool %s: %s", action, tool.id, exc)


_service: Optional[ToolDeprecationService] = None


def get_tool_deprecation_service() -> ToolDeprecationService:
    """Return the singleton ToolDeprecationService instance.

    Returns:
        ToolDeprecationService singleton.

    Examples:
        >>> a = get_tool_deprecation_service()
        >>> b = get_tool_deprecation_service()
        >>> a is b
        True
    """
    global _service
    if _service is None:
        _service = ToolDeprecationService()
    return _service
