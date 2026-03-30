# -*- coding: utf-8 -*-
"""Conversational Tool Discovery API Router.

Exposes endpoints for multi-turn conversational tool discovery:

- POST   /api/discovery/conversations          – Send a message; creates a
  new session when session_id is omitted.
- GET    /api/discovery/conversations/{sid}    – Retrieve full session history.
- DELETE /api/discovery/conversations/{sid}    – Delete a session and its turns.

Copyright 2025
SPDX-License-Identifier: Apache-2.0
Authors: Group 19
"""

# Standard
import logging

# Third-Party
from fastapi import APIRouter, Depends, HTTPException
from sqlalchemy.orm import Session

# First-Party
from mcpgateway.auth import get_db
from mcpgateway.middleware.rbac import get_current_user_with_permissions
from mcpgateway.schemas import (
    ConversationDeleteResponse,
    ConversationHistoryResponse,
    ConversationMessageRequest,
    ConversationMessageResponse,
)
from mcpgateway.services.conversation_discovery_service import get_conversation_discovery_service

logger = logging.getLogger(__name__)

router = APIRouter(
    prefix="/api/discovery/conversations",
    tags=["Conversational Tool Discovery"],
)


@router.post(
    "",
    response_model=ConversationMessageResponse,
    summary="Send a discovery message",
    description=(
        "Send a natural-language message to discover tools. "
        "Omit `session_id` to start a new session. "
        "Subsequent messages in the same session can reference prior results "
        "using phrases like 'tell me more about the first one'."
    ),
)
async def post_message(
    request: ConversationMessageRequest,
    current_user: dict = Depends(get_current_user_with_permissions),
    db: Session = Depends(get_db),
) -> ConversationMessageResponse:
    """Process a conversational discovery message.

    Args:
        request: The user message and optional session context.
        current_user: Authenticated user context from RBAC middleware.
        db: SQLAlchemy session.

    Returns:
        ConversationMessageResponse with matched tools and suggestions.
    """
    user_email: str = current_user.get("email", "")
    svc = get_conversation_discovery_service()
    return await svc.process_message(
        user_email=user_email,
        message=request.message,
        db=db,
        session_id=request.session_id,
        include_suggestions=request.include_suggestions,
        max_results=request.max_results,
    )


@router.get(
    "/{session_id}",
    response_model=ConversationHistoryResponse,
    summary="Get conversation history",
    description="Retrieve the full turn-by-turn history of a conversation session.",
)
async def get_history(
    session_id: str,
    current_user: dict = Depends(get_current_user_with_permissions),
    db: Session = Depends(get_db),
) -> ConversationHistoryResponse:
    """Retrieve the history of a conversation session.

    Args:
        session_id: UUID of the session to retrieve.
        current_user: Authenticated user context.
        db: SQLAlchemy session.

    Returns:
        ConversationHistoryResponse with all turns.

    Raises:
        HTTPException: 404 if the session does not exist or belongs to another user.
    """
    user_email: str = current_user.get("email", "")
    svc = get_conversation_discovery_service()
    try:
        return svc.get_history(session_id, user_email, db)
    except KeyError:
        raise HTTPException(status_code=404, detail=f"Session '{session_id}' not found")


@router.delete(
    "/{session_id}",
    response_model=ConversationDeleteResponse,
    summary="Delete a conversation session",
    description="Delete a conversation session and all its turns. Returns deleted=false if the session was not found.",
)
async def delete_session(
    session_id: str,
    current_user: dict = Depends(get_current_user_with_permissions),
    db: Session = Depends(get_db),
) -> ConversationDeleteResponse:
    """Delete a conversation session.

    Args:
        session_id: UUID of the session to delete.
        current_user: Authenticated user context.
        db: SQLAlchemy session.

    Returns:
        ConversationDeleteResponse confirming deletion.
    """
    user_email: str = current_user.get("email", "")
    svc = get_conversation_discovery_service()
    return svc.delete_session(session_id, user_email, db)
