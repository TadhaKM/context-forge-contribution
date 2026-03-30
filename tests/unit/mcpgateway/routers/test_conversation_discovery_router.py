# -*- coding: utf-8 -*-
"""Location: ./tests/unit/mcpgateway/routers/test_conversation_discovery_router.py
Copyright 2025
SPDX-License-Identifier: Apache-2.0
Authors: Group 19

Unit tests for the Conversational Tool Discovery router.

Tests call the handler functions directly (bypassing HTTP), mocking the
service layer and RBAC dependencies. Covers:

- POST   /api/discovery/conversations  (post_message)
- GET    /api/discovery/conversations/{session_id}  (get_history)
- DELETE /api/discovery/conversations/{session_id}  (delete_session)
"""

# Standard
import uuid
from unittest.mock import AsyncMock, MagicMock, patch

# Third-Party
import pytest
from fastapi import HTTPException

# First-Party
from mcpgateway.routers.conversation_discovery_router import (
    delete_session,
    get_history,
    post_message,
)
from mcpgateway.schemas import (
    ConversationDeleteResponse,
    ConversationHistoryResponse,
    ConversationMessageRequest,
    ConversationMessageResponse,
    ConversationTurnOut,
)
from mcpgateway.db import utc_now


# ---------------------------------------------------------------------------
# Shared helpers
# ---------------------------------------------------------------------------

_USER_CTX = {"email": "user@example.com", "username": "user", "roles": ["viewer"]}
_NOW = utc_now()


def _make_message_response(session_id=None):
    return ConversationMessageResponse(
        session_id=session_id or str(uuid.uuid4()),
        tools=[{"name": "tool_a", "description": "A tool", "score": 0.9}],
        suggestions=["Tell me more about tool_a"],
        refined_query="JWT validation tools",
        turn_number=1,
    )


def _make_history_response(session_id=None):
    turn = ConversationTurnOut(
        role="user",
        message="Find JWT tools",
        resolved_tool_names=[],
        timestamp=_NOW,
    )
    return ConversationHistoryResponse(
        session_id=session_id or str(uuid.uuid4()),
        turns=[turn],
        created_at=_NOW,
        last_accessed=_NOW,
    )


# ---------------------------------------------------------------------------
# post_message
# ---------------------------------------------------------------------------


class TestPostMessage:
    @pytest.mark.asyncio
    async def test_creates_new_session(self):
        """Omitting session_id creates a new session."""
        expected = _make_message_response()
        mock_svc = MagicMock()
        mock_svc.process_message = AsyncMock(return_value=expected)

        request = ConversationMessageRequest(message="Find JWT tools")

        with patch("mcpgateway.routers.conversation_discovery_router.get_conversation_discovery_service", return_value=mock_svc):
            result = await post_message(request, current_user=_USER_CTX, db=MagicMock())

        assert result.session_id == expected.session_id
        mock_svc.process_message.assert_awaited_once_with(
            user_email="user@example.com",
            message="Find JWT tools",
            db=result.__class__.__mro__[0] if False else mock_svc.process_message.call_args.kwargs.get("db") or mock_svc.process_message.call_args[1].get("db"),
            session_id=None,
            include_suggestions=True,
            max_results=10,
        )

    @pytest.mark.asyncio
    async def test_resumes_existing_session(self):
        """Providing session_id passes it through to the service."""
        sid = str(uuid.uuid4())
        expected = _make_message_response(session_id=sid)
        mock_svc = MagicMock()
        mock_svc.process_message = AsyncMock(return_value=expected)

        request = ConversationMessageRequest(session_id=sid, message="More tools")

        with patch("mcpgateway.routers.conversation_discovery_router.get_conversation_discovery_service", return_value=mock_svc):
            result = await post_message(request, current_user=_USER_CTX, db=MagicMock())

        assert result.session_id == sid
        call_kwargs = mock_svc.process_message.call_args[1]
        assert call_kwargs["session_id"] == sid

    @pytest.mark.asyncio
    async def test_passes_user_email_from_context(self):
        """The user email from the RBAC context is forwarded to the service."""
        mock_svc = MagicMock()
        mock_svc.process_message = AsyncMock(return_value=_make_message_response())

        request = ConversationMessageRequest(message="x")
        user_ctx = {"email": "alice@example.com"}

        with patch("mcpgateway.routers.conversation_discovery_router.get_conversation_discovery_service", return_value=mock_svc):
            await post_message(request, current_user=user_ctx, db=MagicMock())

        call_kwargs = mock_svc.process_message.call_args[1]
        assert call_kwargs["user_email"] == "alice@example.com"

    @pytest.mark.asyncio
    async def test_passes_include_suggestions_false(self):
        """include_suggestions=False is forwarded to the service."""
        mock_svc = MagicMock()
        mock_svc.process_message = AsyncMock(return_value=_make_message_response())

        request = ConversationMessageRequest(message="x", include_suggestions=False)

        with patch("mcpgateway.routers.conversation_discovery_router.get_conversation_discovery_service", return_value=mock_svc):
            await post_message(request, current_user=_USER_CTX, db=MagicMock())

        assert mock_svc.process_message.call_args[1]["include_suggestions"] is False

    @pytest.mark.asyncio
    async def test_passes_max_results(self):
        """Custom max_results is forwarded to the service."""
        mock_svc = MagicMock()
        mock_svc.process_message = AsyncMock(return_value=_make_message_response())

        request = ConversationMessageRequest(message="x", max_results=20)

        with patch("mcpgateway.routers.conversation_discovery_router.get_conversation_discovery_service", return_value=mock_svc):
            await post_message(request, current_user=_USER_CTX, db=MagicMock())

        assert mock_svc.process_message.call_args[1]["max_results"] == 20

    @pytest.mark.asyncio
    async def test_returns_empty_tools_when_none_found(self):
        """A response with no tools is valid and propagated correctly."""
        empty_response = ConversationMessageResponse(
            session_id=str(uuid.uuid4()),
            tools=[],
            suggestions=["Try broadening your search"],
            refined_query="xyz",
            turn_number=1,
        )
        mock_svc = MagicMock()
        mock_svc.process_message = AsyncMock(return_value=empty_response)

        request = ConversationMessageRequest(message="xyzzy")

        with patch("mcpgateway.routers.conversation_discovery_router.get_conversation_discovery_service", return_value=mock_svc):
            result = await post_message(request, current_user=_USER_CTX, db=MagicMock())

        assert result.tools == []

    @pytest.mark.asyncio
    async def test_missing_email_in_context_uses_empty_string(self):
        """If email is absent from the user context an empty string is used."""
        mock_svc = MagicMock()
        mock_svc.process_message = AsyncMock(return_value=_make_message_response())

        request = ConversationMessageRequest(message="x")

        with patch("mcpgateway.routers.conversation_discovery_router.get_conversation_discovery_service", return_value=mock_svc):
            await post_message(request, current_user={}, db=MagicMock())

        assert mock_svc.process_message.call_args[1]["user_email"] == ""


# ---------------------------------------------------------------------------
# get_history
# ---------------------------------------------------------------------------


class TestGetHistory:
    @pytest.mark.asyncio
    async def test_returns_history_for_valid_session(self):
        """A valid session_id returns the full conversation history."""
        sid = str(uuid.uuid4())
        expected = _make_history_response(session_id=sid)
        mock_svc = MagicMock()
        mock_svc.get_history = MagicMock(return_value=expected)

        with patch("mcpgateway.routers.conversation_discovery_router.get_conversation_discovery_service", return_value=mock_svc):
            result = await get_history(sid, current_user=_USER_CTX, db=MagicMock())

        assert result.session_id == sid
        assert len(result.turns) == 1

    @pytest.mark.asyncio
    async def test_raises_404_when_session_not_found(self):
        """KeyError from the service is translated to a 404 HTTP exception."""
        mock_svc = MagicMock()
        mock_svc.get_history = MagicMock(side_effect=KeyError("nonexistent"))

        with patch("mcpgateway.routers.conversation_discovery_router.get_conversation_discovery_service", return_value=mock_svc):
            with pytest.raises(HTTPException) as exc_info:
                await get_history("nonexistent", current_user=_USER_CTX, db=MagicMock())

        assert exc_info.value.status_code == 404

    @pytest.mark.asyncio
    async def test_passes_user_email_to_service(self):
        """The user email is forwarded so sessions are user-scoped."""
        sid = str(uuid.uuid4())
        expected = _make_history_response(session_id=sid)
        mock_svc = MagicMock()
        mock_svc.get_history = MagicMock(return_value=expected)
        user_ctx = {"email": "bob@example.com"}

        with patch("mcpgateway.routers.conversation_discovery_router.get_conversation_discovery_service", return_value=mock_svc):
            await get_history(sid, current_user=user_ctx, db=MagicMock())

        mock_svc.get_history.assert_called_once_with(sid, "bob@example.com", mock_svc.get_history.call_args[0][2])

    @pytest.mark.asyncio
    async def test_empty_turns_returned_correctly(self):
        """A session with no turns returns an empty list."""
        sid = str(uuid.uuid4())
        empty_history = ConversationHistoryResponse(
            session_id=sid,
            turns=[],
            created_at=_NOW,
            last_accessed=_NOW,
        )
        mock_svc = MagicMock()
        mock_svc.get_history = MagicMock(return_value=empty_history)

        with patch("mcpgateway.routers.conversation_discovery_router.get_conversation_discovery_service", return_value=mock_svc):
            result = await get_history(sid, current_user=_USER_CTX, db=MagicMock())

        assert result.turns == []


# ---------------------------------------------------------------------------
# delete_session
# ---------------------------------------------------------------------------


class TestDeleteSession:
    @pytest.mark.asyncio
    async def test_deletes_existing_session(self):
        """A valid session_id returns deleted=True."""
        sid = str(uuid.uuid4())
        mock_svc = MagicMock()
        mock_svc.delete_session = MagicMock(return_value=ConversationDeleteResponse(session_id=sid, deleted=True))

        with patch("mcpgateway.routers.conversation_discovery_router.get_conversation_discovery_service", return_value=mock_svc):
            result = await delete_session(sid, current_user=_USER_CTX, db=MagicMock())

        assert result.deleted is True
        assert result.session_id == sid

    @pytest.mark.asyncio
    async def test_returns_deleted_false_for_missing_session(self):
        """A missing session_id returns deleted=False (not a 404)."""
        sid = "nonexistent-id"
        mock_svc = MagicMock()
        mock_svc.delete_session = MagicMock(return_value=ConversationDeleteResponse(session_id=sid, deleted=False))

        with patch("mcpgateway.routers.conversation_discovery_router.get_conversation_discovery_service", return_value=mock_svc):
            result = await delete_session(sid, current_user=_USER_CTX, db=MagicMock())

        assert result.deleted is False

    @pytest.mark.asyncio
    async def test_passes_user_email_to_service(self):
        """The user email is forwarded so only the owner can delete."""
        sid = str(uuid.uuid4())
        mock_svc = MagicMock()
        mock_svc.delete_session = MagicMock(return_value=ConversationDeleteResponse(session_id=sid, deleted=True))
        user_ctx = {"email": "carol@example.com"}

        with patch("mcpgateway.routers.conversation_discovery_router.get_conversation_discovery_service", return_value=mock_svc):
            await delete_session(sid, current_user=user_ctx, db=MagicMock())

        call_args = mock_svc.delete_session.call_args[0]
        assert call_args[0] == sid
        assert call_args[1] == "carol@example.com"

    @pytest.mark.asyncio
    async def test_missing_email_in_context_uses_empty_string(self):
        """If email is absent an empty string is used (no crash)."""
        sid = str(uuid.uuid4())
        mock_svc = MagicMock()
        mock_svc.delete_session = MagicMock(return_value=ConversationDeleteResponse(session_id=sid, deleted=True))

        with patch("mcpgateway.routers.conversation_discovery_router.get_conversation_discovery_service", return_value=mock_svc):
            await delete_session(sid, current_user={}, db=MagicMock())

        assert mock_svc.delete_session.call_args[0][1] == ""
