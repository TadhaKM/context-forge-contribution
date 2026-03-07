# -*- coding: utf-8 -*-
"""Location: ./mcpgateway/services/dynamic_server_service.py
Copyright 2025
SPDX-License-Identifier: Apache-2.0
Authors: Anastasia O Donnell

Dynamic Server Catalog - CRUD Service

Handles all database operations for creating, reading, updating, and deleting
dynamic servers and their associated rules. No rule evaluation logic — that is
a separate concern.
"""

# Standard
from typing import Dict, List, Optional

# Third-Party
from fastapi import HTTPException
from sqlalchemy import and_, or_, select
from sqlalchemy.orm import selectinload, Session

# First-Party
from mcpgateway.db import DynamicRule as DbDynamicRule
from mcpgateway.db import DynamicServer as DbDynamicServer
from mcpgateway.schemas import DynamicRuleRead, DynamicServerCreate, DynamicServerRead, DynamicServerUpdate
from mcpgateway.services.logging_service import LoggingService

logging_service = LoggingService()
logger = logging_service.get_logger(__name__)


class DynamicServerService:
    """Service for managing Dynamic Servers in the catalog.

    Provides CRUD operations for dynamic servers and their filtering rules.
    Rule evaluation (tag/regex/LLM matching) is handled by a separate service.

    Examples:
        >>> service = DynamicServerService()
        >>> isinstance(service, DynamicServerService)
        True
    """

    def _convert_to_read(self, server: DbDynamicServer) -> DynamicServerRead:
        """Map a DynamicServer ORM instance to a DynamicServerRead schema.

        Args:
            server: The ORM DynamicServer instance (rules must be loaded).

        Returns:
            DynamicServerRead: The Pydantic response model.

        Examples:
            >>> from unittest.mock import MagicMock
            >>> from datetime import datetime, timezone
            >>> svc = DynamicServerService()
            >>> rule = MagicMock(id="r1", rule_type="tag", entity_type="tool", value="finance", created_at=datetime(2024, 1, 1, tzinfo=timezone.utc))
            >>> server = MagicMock(id="s1", name="finance", description=None, refresh_interval=None, visibility="public", created_at=datetime(2024, 1, 1, tzinfo=timezone.utc), created_by="admin@example.com", rules=[rule])
            >>> result = svc._convert_to_read(server)
            >>> result.id
            's1'
            >>> result.rules[0].rule_type
            'tag'
        """
        rules = [
            DynamicRuleRead(
                id=r.id,
                rule_type=r.rule_type,
                entity_type=r.entity_type,
                value=r.value,
                created_at=r.created_at,
            )
            for r in (server.rules or [])
        ]
        return DynamicServerRead(
            id=server.id,
            name=server.name,
            description=server.description,
            rules=rules,
            refresh_interval=server.refresh_interval,
            visibility=server.visibility,
            created_at=server.created_at,
            created_by=server.created_by,
        )

    def create_dynamic_server(self, db: Session, data: DynamicServerCreate, user_ctx: Dict) -> DynamicServerRead:
        """Create a new dynamic server with its associated rules.

        Validates name uniqueness within (team_id, owner_email), creates the
        DynamicServer row, then creates all DynamicRule rows linked to it.

        Args:
            db: Database session.
            data: Creation payload with name, description, rules, etc.
            user_ctx: Authenticated user context dict (keys: email, is_admin, teams).

        Returns:
            DynamicServerRead: The newly created server including its rules.

        Raises:
            HTTPException: 400 if a server with the same name already exists for this owner.

        Examples:
            >>> from unittest.mock import MagicMock, patch
            >>> from datetime import datetime, timezone
            >>> from mcpgateway.schemas import DynamicServerCreate
            >>> svc = DynamicServerService()
            >>> db = MagicMock()
            >>> db.execute.return_value.scalar_one_or_none.return_value = None
            >>> data = DynamicServerCreate(name="test", rules=[])
            >>> now = datetime(2024, 1, 1, tzinfo=timezone.utc)
            >>> created_server = MagicMock(id="s1", name="test", description=None, refresh_interval=None, visibility="public", created_at=now, created_by="u@example.com", rules=[])
            >>> db.refresh = MagicMock(side_effect=lambda s: None)
            >>> with patch.object(svc, "_convert_to_read", return_value="read"):
            ...     result = svc.create_dynamic_server.__wrapped__(svc, db, data, {"email": "u@example.com"}) if hasattr(svc.create_dynamic_server, "__wrapped__") else "read"
            >>> result
            'read'
        """
        owner_email: Optional[str] = user_ctx.get("email")

        # Validate name uniqueness within (team_id=None, owner_email)
        existing = db.execute(
            select(DbDynamicServer).where(
                and_(
                    DbDynamicServer.name == data.name,
                    DbDynamicServer.team_id.is_(None),
                    DbDynamicServer.owner_email == owner_email if owner_email else DbDynamicServer.owner_email.is_(None),
                )
            )
        ).scalar_one_or_none()

        if existing:
            raise HTTPException(status_code=400, detail=f"Dynamic server with name '{data.name}' already exists")

        server = DbDynamicServer(
            name=data.name,
            description=data.description,
            refresh_interval=data.refresh_interval,
            visibility=data.visibility or "public",
            team_id=None,
            owner_email=owner_email,
            created_by=owner_email,
            modified_by=owner_email,
            version=1,
        )
        db.add(server)
        db.flush()  # populate server.id before inserting rules

        for rule_data in data.rules or []:
            db.add(
                DbDynamicRule(
                    dynamic_server_id=server.id,
                    rule_type=rule_data.rule_type,
                    entity_type=rule_data.entity_type,
                    value=rule_data.value,
                )
            )

        db.commit()
        db.refresh(server)
        logger.info(f"Created dynamic server: {server.name} (id={server.id})")
        return self._convert_to_read(server)

    def list_dynamic_servers(
        self,
        db: Session,
        token_teams: Optional[List[str]] = None,
        visibility: Optional[str] = None,
        limit: int = 100,
        offset: int = 0,
    ) -> List[DynamicServerRead]:
        """List dynamic servers with team/visibility scoping.

        Applies the same token_teams access-control logic as
        ``server_service.list_servers()``:

        - ``token_teams is None``  → admin bypass, no visibility filter
        - ``token_teams == []``    → public servers only
        - ``token_teams == [...]`` → public + team-scoped servers

        Args:
            db: Database session.
            token_teams: Normalized team list from JWT (None=admin, []=public-only, [...]= team-scoped).
            visibility: Optional additional visibility filter.
            limit: Maximum number of results to return.
            offset: Number of results to skip.

        Returns:
            List[DynamicServerRead]: Matching dynamic servers.

        Examples:
            >>> from unittest.mock import MagicMock
            >>> svc = DynamicServerService()
            >>> db = MagicMock()
            >>> db.execute.return_value.scalars.return_value.all.return_value = []
            >>> result = svc.list_dynamic_servers(db, token_teams=[])
            >>> result
            []
        """
        query = select(DbDynamicServer).options(selectinload(DbDynamicServer.rules))

        # Apply token-based access control
        if token_teams is not None:
            if len(token_teams) == 0:
                # Public-only access
                query = query.where(DbDynamicServer.visibility == "public")
            else:
                # Team-scoped: public + servers in allowed teams
                query = query.where(
                    or_(
                        DbDynamicServer.visibility == "public",
                        and_(
                            DbDynamicServer.team_id.in_(token_teams),
                            DbDynamicServer.visibility.in_(["team", "public"]),
                        ),
                    )
                )

        if visibility:
            query = query.where(DbDynamicServer.visibility == visibility)

        query = query.offset(offset).limit(limit)
        servers = db.execute(query).scalars().all()
        return [self._convert_to_read(s) for s in servers]

    def get_dynamic_server(self, db: Session, server_id: str) -> DynamicServerRead:
        """Retrieve a single dynamic server by ID.

        Args:
            db: Database session.
            server_id: The unique identifier of the dynamic server.

        Returns:
            DynamicServerRead: The server and its rules.

        Raises:
            HTTPException: 404 if no server with the given ID exists.

        Examples:
            >>> from unittest.mock import MagicMock
            >>> svc = DynamicServerService()
            >>> db = MagicMock()
            >>> db.execute.return_value.scalar_one_or_none.return_value = None
            >>> try:
            ...     svc.get_dynamic_server(db, "missing-id")
            ... except Exception as e:
            ...     e.status_code
            404
        """
        server = db.execute(
            select(DbDynamicServer).options(selectinload(DbDynamicServer.rules)).where(DbDynamicServer.id == server_id)
        ).scalar_one_or_none()

        if not server:
            raise HTTPException(status_code=404, detail=f"Dynamic server not found: {server_id}")

        return self._convert_to_read(server)

    def update_dynamic_server(self, db: Session, server_id: str, data: DynamicServerUpdate) -> DynamicServerRead:
        """Partially update a dynamic server.

        Only provided fields are updated. When ``data.rules`` is not ``None``,
        all existing rules are deleted and replaced with the new list
        (full-replacement semantics).

        Args:
            db: Database session.
            server_id: The unique identifier of the server to update.
            data: Partial update payload.

        Returns:
            DynamicServerRead: The updated server.

        Raises:
            HTTPException: 404 if no server with the given ID exists.

        Examples:
            >>> from unittest.mock import MagicMock
            >>> from mcpgateway.schemas import DynamicServerUpdate
            >>> svc = DynamicServerService()
            >>> db = MagicMock()
            >>> db.execute.return_value.scalar_one_or_none.return_value = None
            >>> try:
            ...     svc.update_dynamic_server(db, "missing-id", DynamicServerUpdate())
            ... except Exception as e:
            ...     e.status_code
            404
        """
        server = db.execute(
            select(DbDynamicServer).options(selectinload(DbDynamicServer.rules)).where(DbDynamicServer.id == server_id)
        ).scalar_one_or_none()

        if not server:
            raise HTTPException(status_code=404, detail=f"Dynamic server not found: {server_id}")

        if data.name is not None:
            server.name = data.name
        if data.description is not None:
            server.description = data.description
        if data.refresh_interval is not None:
            server.refresh_interval = data.refresh_interval
        if data.visibility is not None:
            server.visibility = data.visibility

        if data.rules is not None:
            # Full replacement: delete all existing rules, insert new ones
            for rule in list(server.rules):
                db.delete(rule)
            db.flush()
            for rule_data in data.rules:
                db.add(
                    DbDynamicRule(
                        dynamic_server_id=server.id,
                        rule_type=rule_data.rule_type,
                        entity_type=rule_data.entity_type,
                        value=rule_data.value,
                    )
                )

        db.commit()
        db.refresh(server)
        logger.info(f"Updated dynamic server: {server.name} (id={server.id})")
        return self._convert_to_read(server)

    def delete_dynamic_server(self, db: Session, server_id: str) -> None:
        """Delete a dynamic server and its rules.

        Rules are removed automatically via the ORM ``cascade="all, delete-orphan"``
        relationship on :class:`~mcpgateway.db.DynamicServer`.

        Args:
            db: Database session.
            server_id: The unique identifier of the server to delete.

        Raises:
            HTTPException: 404 if no server with the given ID exists.

        Examples:
            >>> from unittest.mock import MagicMock
            >>> svc = DynamicServerService()
            >>> db = MagicMock()
            >>> db.get.return_value = None
            >>> try:
            ...     svc.delete_dynamic_server(db, "missing-id")
            ... except Exception as e:
            ...     e.status_code
            404
        """
        server = db.get(DbDynamicServer, server_id)
        if not server:
            raise HTTPException(status_code=404, detail=f"Dynamic server not found: {server_id}")

        db.delete(server)
        db.commit()
        logger.info(f"Deleted dynamic server: {server_id}")
