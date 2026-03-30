# -*- coding: utf-8 -*-
"""Conversation discovery service for the conversational tool discovery interface.

Manages conversation sessions and turns, runs semantic search against the user's
message, resolves natural-language references to prior results, and generates
follow-up suggestions.

Copyright 2025
SPDX-License-Identifier: Apache-2.0
Authors: Group 19
"""

import json
import logging
import uuid
from datetime import timedelta
from typing import Any, Dict, List, Optional

from sqlalchemy.orm import Session

from mcpgateway.config import settings
from mcpgateway.db import ConversationSession, ConversationTurn, utc_now
from mcpgateway.schemas import (
    ConversationDeleteResponse,
    ConversationHistoryResponse,
    ConversationMessageResponse,
    ConversationTurnOut,
)

logger = logging.getLogger(__name__)

# Ordinal words mapped to zero-based list indices
_ORDINALS: Dict[str, int] = {
    "first": 0,
    "1st": 0,
    "second": 1,
    "2nd": 1,
    "third": 2,
    "3rd": 2,
    "fourth": 3,
    "4th": 3,
}


def _resolve_references(message: str, prior_turns: List[ConversationTurn]) -> str:
    """Resolve natural-language references such as "use the first one" to a concrete query.

    Scans the message for ordinal words and, when found, looks back through the
    most recent assistant turn to find the tool at that position.

    Args:
        message: The raw user message.
        prior_turns: Ordered list of previous conversation turns.

    Returns:
        The resolved query string (unchanged if no reference is found).

    Examples:
        >>> _resolve_references("tell me more about the first one", [])
        'tell me more about the first one'
    """
    message_lower = message.lower()
    for word, idx in _ORDINALS.items():
        if word in message_lower:
            for turn in reversed(prior_turns):
                if turn.role == "assistant" and turn.resolved_tool_names:
                    tool_names: List[str] = json.loads(turn.resolved_tool_names)
                    if idx < len(tool_names):
                        return f"tools similar to {tool_names[idx]}"
            break
    return message


def _generate_suggestions(query: str, tool_names: List[str]) -> List[str]:
    """Build a short list of follow-up prompt suggestions.

    Args:
        query: The resolved query used for the current search.
        tool_names: Names of the tools returned in this turn.

    Returns:
        Up to four suggestion strings.

    Examples:
        >>> suggestions = _generate_suggestions("JWT validation", ["jwt_validator"])
        >>> len(suggestions) > 0
        True
    """
    suggestions: List[str] = []
    if tool_names:
        suggestions.append(f"Tell me more about {tool_names[0]}")
        if len(tool_names) > 1:
            suggestions.append(f"Find tools similar to {tool_names[0]}")
    suggestions.append(f"Show tools related to {query} with authentication support")
    suggestions.append("Filter to tools with the highest reliability scores")
    return suggestions[:4]


class ConversationDiscoveryService:
    """Service for managing multi-turn conversational tool discovery sessions.

    Each call to :meth:`process_message` creates or resumes a
    :class:`~mcpgateway.db.ConversationSession`, stores a user turn and an
    assistant turn, runs semantic search, and returns results with follow-up
    suggestions.

    Examples:
        >>> svc = ConversationDiscoveryService()
        >>> isinstance(svc, ConversationDiscoveryService)
        True
    """

    async def process_message(
        self,
        user_email: str,
        message: str,
        db: Session,
        session_id: Optional[str] = None,
        include_suggestions: bool = True,
        max_results: int = 10,
    ) -> ConversationMessageResponse:
        """Process a user message in the conversational discovery flow.

        Creates or retrieves a session, resolves natural-language references to
        prior results, runs semantic search, persists both turns (user +
        assistant), and returns tools with optional follow-up suggestions.

        Args:
            user_email: Email of the authenticated user (used as session owner key).
            message: The user's natural-language query.
            db: Active SQLAlchemy session.
            session_id: Existing session ID; omit to start a new session.
            include_suggestions: Whether to include follow-up suggestions.
            max_results: Maximum number of tools to return (1–50).

        Returns:
            :class:`~mcpgateway.schemas.ConversationMessageResponse` with tool
            results, suggestions, and session metadata.

        Examples:
            >>> svc = ConversationDiscoveryService()
            >>> isinstance(svc, ConversationDiscoveryService)
            True
        """
        session = self._get_or_create_session(session_id, user_email, db)
        session.last_accessed = utc_now()
        db.flush()

        prior_turns: List[ConversationTurn] = list(session.turns)
        resolved_query = _resolve_references(message, prior_turns)

        # Run semantic search
        tools: List[Dict[str, Any]] = []
        resolved_tool_names: List[str] = []
        try:
            from mcpgateway.services.semantic_search_service import get_semantic_search_service  # pylint: disable=import-outside-toplevel

            search_svc = get_semantic_search_service()
            results = await search_svc.search_tools(resolved_query[:8192], db, max_results, user_email=user_email)
            for r in results:
                tools.append({"name": r.tool_name, "description": r.description, "score": r.similarity_score})
                resolved_tool_names.append(r.tool_name)
        except Exception as exc:
            logger.warning("Semantic search failed in conversation discovery: %s", exc)

        # Persist user turn
        db.add(
            ConversationTurn(
                session_id=session.session_id,
                role="user",
                message=message,
                resolved_tool_names=None,
                created_at=utc_now(),
            )
        )

        # Build assistant message and persist assistant turn
        if tools:
            tool_list = ", ".join(resolved_tool_names[:5])
            assistant_message = f"Found {len(tools)} tool(s) matching your query: {tool_list}."
        else:
            assistant_message = "No tools found matching your query. Try rephrasing or broadening your search."

        db.add(
            ConversationTurn(
                session_id=session.session_id,
                role="assistant",
                message=assistant_message,
                resolved_tool_names=json.dumps(resolved_tool_names) if resolved_tool_names else None,
                created_at=utc_now(),
            )
        )

        db.commit()
        db.refresh(session)

        # Each user+assistant pair counts as one turn
        turn_number = len(session.turns) // 2

        suggestions = _generate_suggestions(resolved_query, resolved_tool_names) if include_suggestions else []

        return ConversationMessageResponse(
            session_id=session.session_id,
            tools=tools,
            suggestions=suggestions,
            refined_query=resolved_query,
            turn_number=turn_number,
        )

    def get_history(
        self,
        session_id: str,
        user_email: str,
        db: Session,
    ) -> ConversationHistoryResponse:
        """Return the full conversation history for a session.

        Args:
            session_id: UUID of the session to retrieve.
            user_email: Owner email (used to scope the lookup).
            db: Active SQLAlchemy session.

        Returns:
            :class:`~mcpgateway.schemas.ConversationHistoryResponse`.

        Raises:
            KeyError: If the session does not exist or belongs to a different user.

        Examples:
            >>> svc = ConversationDiscoveryService()
            >>> isinstance(svc, ConversationDiscoveryService)
            True
        """
        session = (
            db.query(ConversationSession)
            .filter(
                ConversationSession.session_id == session_id,
                ConversationSession.user_email == user_email,
            )
            .first()
        )
        if not session:
            raise KeyError(session_id)

        turns_out = [
            ConversationTurnOut(
                role=t.role,
                message=t.message,
                resolved_tool_names=json.loads(t.resolved_tool_names) if t.resolved_tool_names else [],
                timestamp=t.created_at,
            )
            for t in session.turns
        ]

        return ConversationHistoryResponse(
            session_id=session.session_id,
            turns=turns_out,
            created_at=session.created_at,
            last_accessed=session.last_accessed,
        )

    def delete_session(
        self,
        session_id: str,
        user_email: str,
        db: Session,
    ) -> ConversationDeleteResponse:
        """Delete a conversation session and all its turns.

        Args:
            session_id: UUID of the session to delete.
            user_email: Owner email (used to scope the lookup).
            db: Active SQLAlchemy session.

        Returns:
            :class:`~mcpgateway.schemas.ConversationDeleteResponse` with
            ``deleted=True`` on success or ``deleted=False`` if not found.

        Examples:
            >>> svc = ConversationDiscoveryService()
            >>> isinstance(svc, ConversationDiscoveryService)
            True
        """
        session = (
            db.query(ConversationSession)
            .filter(
                ConversationSession.session_id == session_id,
                ConversationSession.user_email == user_email,
            )
            .first()
        )
        if not session:
            return ConversationDeleteResponse(session_id=session_id, deleted=False)

        db.delete(session)
        db.commit()
        return ConversationDeleteResponse(session_id=session_id, deleted=True)

    # ------------------------------------------------------------------
    # Internal helpers
    # ------------------------------------------------------------------

    def _get_or_create_session(
        self,
        session_id: Optional[str],
        user_email: str,
        db: Session,
    ) -> ConversationSession:
        """Retrieve an existing session or create a new one.

        Args:
            session_id: Existing session UUID, or None to create.
            user_email: Owner email.
            db: Active SQLAlchemy session.

        Returns:
            A :class:`~mcpgateway.db.ConversationSession` instance.
        """
        if session_id:
            existing = (
                db.query(ConversationSession)
                .filter(
                    ConversationSession.session_id == session_id,
                    ConversationSession.user_email == user_email,
                )
                .first()
            )
            if existing:
                return existing

        now = utc_now()
        session = ConversationSession(
            session_id=str(uuid.uuid4()),
            user_email=user_email,
            created_at=now,
            last_accessed=now,
            expires_at=now + timedelta(seconds=settings.session_ttl),
        )
        db.add(session)
        db.flush()
        return session


_service: Optional[ConversationDiscoveryService] = None


def get_conversation_discovery_service() -> ConversationDiscoveryService:
    """Return the singleton :class:`ConversationDiscoveryService` instance.

    Returns:
        ConversationDiscoveryService: The shared service instance.

    Examples:
        >>> svc = get_conversation_discovery_service()
        >>> isinstance(svc, ConversationDiscoveryService)
        True
    """
    global _service  # noqa: PLW0603
    if _service is None:
        _service = ConversationDiscoveryService()
    return _service
