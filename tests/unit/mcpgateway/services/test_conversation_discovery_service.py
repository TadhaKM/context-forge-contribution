# -*- coding: utf-8 -*-
"""Location: ./tests/unit/mcpgateway/services/test_conversation_discovery_service.py
Copyright 2025
SPDX-License-Identifier: Apache-2.0
Authors: Group 19

Unit tests for ConversationDiscoveryService and its helpers.

Covers:
- _resolve_references  — pure function for ordinal reference resolution
- _generate_suggestions — pure function for follow-up prompt generation
- ConversationDiscoveryService.process_message — full async flow
- ConversationDiscoveryService.get_history     — history retrieval
- ConversationDiscoveryService.delete_session  — session deletion
- ConversationDiscoveryService._get_or_create_session — session lifecycle
- get_conversation_discovery_service           — singleton accessor
"""

# Standard
import json
import uuid
from datetime import timedelta
from unittest.mock import AsyncMock, MagicMock, patch

# Third-Party
import pytest

# First-Party
from mcpgateway.db import ConversationSession, ConversationTurn, utc_now
from mcpgateway.schemas import ToolSearchResult
from mcpgateway.services.conversation_discovery_service import (
    ConversationDiscoveryService,
    _generate_suggestions,
    _resolve_references,
    get_conversation_discovery_service,
)


# ---------------------------------------------------------------------------
# Fixtures
# ---------------------------------------------------------------------------


@pytest.fixture
def svc():
    return ConversationDiscoveryService()


@pytest.fixture
def mock_db():
    db = MagicMock()
    db.query.return_value.filter.return_value.first.return_value = None
    return db


def _make_session(user_email="user@example.com", turns=None):
    """Build an in-memory ConversationSession with optional turns."""
    session = ConversationSession(
        session_id=str(uuid.uuid4()),
        user_email=user_email,
        created_at=utc_now(),
        last_accessed=utc_now(),
        expires_at=utc_now() + timedelta(hours=1),
    )
    session.turns = turns or []
    return session


def _make_turn(role="user", message="hello", tool_names=None):
    turn = ConversationTurn(
        id=1,
        session_id="test-session",
        role=role,
        message=message,
        resolved_tool_names=json.dumps(tool_names) if tool_names else None,
        created_at=utc_now(),
    )
    return turn


# ---------------------------------------------------------------------------
# _resolve_references
# ---------------------------------------------------------------------------


class TestResolveReferences:
    def test_no_ordinal_returns_original(self):
        result = _resolve_references("find JWT tools", [])
        assert result == "find JWT tools"

    def test_first_with_prior_assistant_turn(self):
        turn = _make_turn(role="assistant", tool_names=["jwt_validator", "auth_service"])
        result = _resolve_references("tell me more about the first one", [turn])
        assert result == "tools similar to jwt_validator"

    def test_second_with_prior_assistant_turn(self):
        turn = _make_turn(role="assistant", tool_names=["tool_a", "tool_b", "tool_c"])
        result = _resolve_references("use the second one", [turn])
        assert result == "tools similar to tool_b"

    def test_third_ordinal(self):
        turn = _make_turn(role="assistant", tool_names=["a", "b", "c"])
        result = _resolve_references("show me the third", [turn])
        assert result == "tools similar to c"

    def test_ordinal_out_of_range_returns_original(self):
        """If the referenced index exceeds available tools, fall back to original."""
        turn = _make_turn(role="assistant", tool_names=["only_one"])
        result = _resolve_references("use the second one", [turn])
        assert result == "use the second one"

    def test_no_prior_assistant_turn_returns_original(self):
        user_turn = _make_turn(role="user")
        result = _resolve_references("use the first one", [user_turn])
        assert result == "use the first one"

    def test_uses_most_recent_assistant_turn(self):
        """When multiple assistant turns exist, the most recent wins."""
        old_turn = _make_turn(role="assistant", tool_names=["old_tool"])
        new_turn = _make_turn(role="assistant", tool_names=["new_tool"])
        result = _resolve_references("first one", [old_turn, new_turn])
        assert result == "tools similar to new_tool"

    def test_assistant_turn_without_tool_names_skipped(self):
        """Assistant turns with no resolved_tool_names are skipped."""
        empty_assistant = _make_turn(role="assistant", tool_names=None)
        result = _resolve_references("use the first one", [empty_assistant])
        assert result == "use the first one"

    def test_1st_alias(self):
        turn = _make_turn(role="assistant", tool_names=["tool_x"])
        assert _resolve_references("use the 1st one", [turn]) == "tools similar to tool_x"

    def test_2nd_alias(self):
        turn = _make_turn(role="assistant", tool_names=["a", "b"])
        assert _resolve_references("2nd tool please", [turn]) == "tools similar to b"


# ---------------------------------------------------------------------------
# _generate_suggestions
# ---------------------------------------------------------------------------


class TestGenerateSuggestions:
    def test_with_tools_includes_first_tool_name(self):
        suggestions = _generate_suggestions("JWT validation", ["jwt_validator", "oauth_helper"])
        assert any("jwt_validator" in s for s in suggestions)

    def test_with_single_tool(self):
        suggestions = _generate_suggestions("data tools", ["csv_parser"])
        assert len(suggestions) > 0
        assert any("csv_parser" in s for s in suggestions)

    def test_with_no_tools_still_returns_suggestions(self):
        suggestions = _generate_suggestions("nothing matched", [])
        assert len(suggestions) > 0

    def test_returns_at_most_four(self):
        suggestions = _generate_suggestions("q", ["t1", "t2", "t3", "t4", "t5"])
        assert len(suggestions) <= 4

    def test_suggestions_are_strings(self):
        for s in _generate_suggestions("test", ["tool_a"]):
            assert isinstance(s, str)


# ---------------------------------------------------------------------------
# Singleton
# ---------------------------------------------------------------------------


class TestGetConversationDiscoveryService:
    def test_returns_singleton(self):
        a = get_conversation_discovery_service()
        b = get_conversation_discovery_service()
        assert a is b
        assert isinstance(a, ConversationDiscoveryService)


# ---------------------------------------------------------------------------
# process_message
# ---------------------------------------------------------------------------


class TestProcessMessage:
    @pytest.mark.asyncio
    async def test_creates_new_session_when_none_provided(self, svc, mock_db):
        """When no session_id is given a new session is created and returned."""
        search_results = [ToolSearchResult(tool_name="jwt_tool", description="JWT", similarity_score=0.9)]
        mock_search_svc = MagicMock()
        mock_search_svc.search_tools = AsyncMock(return_value=search_results)

        session = _make_session()
        session.turns = [MagicMock(), MagicMock()]  # 1 exchange = turn_number 1

        mock_db.query.return_value.filter.return_value.first.return_value = None
        mock_db.flush = MagicMock()
        mock_db.add = MagicMock()
        mock_db.commit = MagicMock()
        mock_db.refresh = MagicMock(side_effect=lambda s: setattr(s, "turns", session.turns))

        with patch("mcpgateway.services.semantic_search_service.get_semantic_search_service", return_value=mock_search_svc):
            response = await svc.process_message(
                user_email="user@example.com",
                message="Find JWT tools",
                db=mock_db,
            )

        assert response.session_id is not None
        assert response.refined_query == "Find JWT tools"
        assert len(response.tools) == 1
        assert response.tools[0]["name"] == "jwt_tool"

    @pytest.mark.asyncio
    async def test_resumes_existing_session(self, svc, mock_db):
        """When a valid session_id is provided the existing session is reused."""
        existing = _make_session()
        existing.turns = []
        mock_db.query.return_value.filter.return_value.first.return_value = existing
        mock_db.flush = MagicMock()
        mock_db.add = MagicMock()
        mock_db.commit = MagicMock()
        mock_db.refresh = MagicMock(side_effect=lambda s: setattr(s, "turns", []))

        mock_search_svc = MagicMock()
        mock_search_svc.search_tools = AsyncMock(return_value=[])

        with patch("mcpgateway.services.semantic_search_service.get_semantic_search_service", return_value=mock_search_svc):
            response = await svc.process_message(
                user_email="user@example.com",
                message="More tools",
                db=mock_db,
                session_id=existing.session_id,
            )

        assert response.session_id == existing.session_id

    @pytest.mark.asyncio
    async def test_resolves_ordinal_reference_before_search(self, svc, mock_db):
        """Ordinal references in the message are resolved before calling semantic search."""
        prior_turn = _make_turn(role="assistant", tool_names=["target_tool"])
        existing = _make_session()
        existing.turns = [prior_turn]
        mock_db.query.return_value.filter.return_value.first.return_value = existing
        mock_db.flush = MagicMock()
        mock_db.add = MagicMock()
        mock_db.commit = MagicMock()
        mock_db.refresh = MagicMock(side_effect=lambda s: setattr(s, "turns", existing.turns))

        mock_search_svc = MagicMock()
        mock_search_svc.search_tools = AsyncMock(return_value=[])

        with patch("mcpgateway.services.semantic_search_service.get_semantic_search_service", return_value=mock_search_svc):
            response = await svc.process_message(
                user_email="user@example.com",
                message="use the first one",
                db=mock_db,
                session_id=existing.session_id,
            )

        assert response.refined_query == "tools similar to target_tool"
        call_query = mock_search_svc.search_tools.call_args[0][0]
        assert "target_tool" in call_query

    @pytest.mark.asyncio
    async def test_semantic_search_failure_returns_empty_tools(self, svc, mock_db):
        """If semantic search raises the response still succeeds with empty tools."""
        mock_db.flush = MagicMock()
        mock_db.add = MagicMock()
        mock_db.commit = MagicMock()
        mock_db.refresh = MagicMock(side_effect=lambda s: setattr(s, "turns", []))

        with patch("mcpgateway.services.semantic_search_service.get_semantic_search_service") as mock_getter:
            mock_getter.return_value.search_tools = AsyncMock(side_effect=RuntimeError("embed fail"))
            response = await svc.process_message(
                user_email="user@example.com",
                message="find tools",
                db=mock_db,
            )

        assert response.tools == []
        assert "No tools found" in response.tools or response.tools == []

    @pytest.mark.asyncio
    async def test_suggestions_omitted_when_disabled(self, svc, mock_db):
        """include_suggestions=False returns an empty suggestions list."""
        mock_db.flush = MagicMock()
        mock_db.add = MagicMock()
        mock_db.commit = MagicMock()
        mock_db.refresh = MagicMock(side_effect=lambda s: setattr(s, "turns", []))

        mock_search_svc = MagicMock()
        mock_search_svc.search_tools = AsyncMock(return_value=[])

        with patch("mcpgateway.services.semantic_search_service.get_semantic_search_service", return_value=mock_search_svc):
            response = await svc.process_message(
                user_email="user@example.com",
                message="find tools",
                db=mock_db,
                include_suggestions=False,
            )

        assert response.suggestions == []

    @pytest.mark.asyncio
    async def test_max_results_passed_to_search(self, svc, mock_db):
        """max_results is forwarded to semantic search as the limit argument."""
        mock_db.flush = MagicMock()
        mock_db.add = MagicMock()
        mock_db.commit = MagicMock()
        mock_db.refresh = MagicMock(side_effect=lambda s: setattr(s, "turns", []))

        mock_search_svc = MagicMock()
        mock_search_svc.search_tools = AsyncMock(return_value=[])

        with patch("mcpgateway.services.semantic_search_service.get_semantic_search_service", return_value=mock_search_svc):
            await svc.process_message(
                user_email="user@example.com",
                message="find tools",
                db=mock_db,
                max_results=5,
            )

        call_kwargs = mock_search_svc.search_tools.call_args
        # limit is positional arg 3 (query, db, limit, ...)
        assert call_kwargs[0][2] == 5

    @pytest.mark.asyncio
    async def test_both_turns_added_to_db(self, svc, mock_db):
        """Both user and assistant ConversationTurn objects are added to the db."""
        mock_db.flush = MagicMock()
        mock_db.commit = MagicMock()
        mock_db.refresh = MagicMock(side_effect=lambda s: setattr(s, "turns", [MagicMock(), MagicMock()]))

        added = []
        mock_db.add = MagicMock(side_effect=lambda obj: added.append(obj))

        mock_search_svc = MagicMock()
        mock_search_svc.search_tools = AsyncMock(return_value=[])

        with patch("mcpgateway.services.semantic_search_service.get_semantic_search_service", return_value=mock_search_svc):
            await svc.process_message(
                user_email="user@example.com",
                message="find tools",
                db=mock_db,
            )

        turn_adds = [obj for obj in added if isinstance(obj, ConversationTurn)]
        assert len(turn_adds) == 2
        roles = {t.role for t in turn_adds}
        assert roles == {"user", "assistant"}

    @pytest.mark.asyncio
    async def test_assistant_message_reflects_found_tools(self, svc, mock_db):
        """When tools are found the assistant turn message lists them."""
        results = [ToolSearchResult(tool_name="tool_a", description="d", similarity_score=0.8)]
        mock_db.flush = MagicMock()
        mock_db.commit = MagicMock()
        mock_db.refresh = MagicMock(side_effect=lambda s: setattr(s, "turns", [MagicMock(), MagicMock()]))

        added = []
        mock_db.add = MagicMock(side_effect=lambda obj: added.append(obj))

        with patch("mcpgateway.services.semantic_search_service.get_semantic_search_service") as mock_getter:
            mock_getter.return_value.search_tools = AsyncMock(return_value=results)
            await svc.process_message(
                user_email="user@example.com",
                message="find tools",
                db=mock_db,
            )

        assistant_turn = next(t for t in added if isinstance(t, ConversationTurn) and t.role == "assistant")
        assert "tool_a" in assistant_turn.message

    @pytest.mark.asyncio
    async def test_assistant_turn_stores_tool_names_as_json(self, svc, mock_db):
        """resolved_tool_names on the assistant turn is JSON-encoded."""
        results = [ToolSearchResult(tool_name="tool_x", description="d", similarity_score=0.7)]
        mock_db.flush = MagicMock()
        mock_db.commit = MagicMock()
        mock_db.refresh = MagicMock(side_effect=lambda s: setattr(s, "turns", [MagicMock(), MagicMock()]))

        added = []
        mock_db.add = MagicMock(side_effect=lambda obj: added.append(obj))

        with patch("mcpgateway.services.semantic_search_service.get_semantic_search_service") as mock_getter:
            mock_getter.return_value.search_tools = AsyncMock(return_value=results)
            await svc.process_message(
                user_email="user@example.com",
                message="find tools",
                db=mock_db,
            )

        assistant_turn = next(t for t in added if isinstance(t, ConversationTurn) and t.role == "assistant")
        names = json.loads(assistant_turn.resolved_tool_names)
        assert names == ["tool_x"]

    @pytest.mark.asyncio
    async def test_no_tools_found_assistant_message(self, svc, mock_db):
        """When no tools are found the assistant message says so."""
        mock_db.flush = MagicMock()
        mock_db.commit = MagicMock()
        mock_db.refresh = MagicMock(side_effect=lambda s: setattr(s, "turns", []))

        added = []
        mock_db.add = MagicMock(side_effect=lambda obj: added.append(obj))

        with patch("mcpgateway.services.semantic_search_service.get_semantic_search_service") as mock_getter:
            mock_getter.return_value.search_tools = AsyncMock(return_value=[])
            await svc.process_message(
                user_email="user@example.com",
                message="xyzzy",
                db=mock_db,
            )

        assistant_turn = next(t for t in added if isinstance(t, ConversationTurn) and t.role == "assistant")
        assert "No tools found" in assistant_turn.message


# ---------------------------------------------------------------------------
# get_history
# ---------------------------------------------------------------------------


class TestGetHistory:
    def test_returns_history_for_valid_session(self, svc, mock_db):
        turn = _make_turn(role="user", tool_names=None)
        session = _make_session()
        session.turns = [turn]
        mock_db.query.return_value.filter.return_value.first.return_value = session

        response = svc.get_history(session.session_id, "user@example.com", mock_db)

        assert response.session_id == session.session_id
        assert len(response.turns) == 1
        assert response.turns[0].role == "user"

    def test_raises_key_error_for_missing_session(self, svc, mock_db):
        mock_db.query.return_value.filter.return_value.first.return_value = None

        with pytest.raises(KeyError):
            svc.get_history("nonexistent", "user@example.com", mock_db)

    def test_assistant_turn_resolved_tool_names_decoded(self, svc, mock_db):
        turn = _make_turn(role="assistant", tool_names=["tool_a", "tool_b"])
        session = _make_session()
        session.turns = [turn]
        mock_db.query.return_value.filter.return_value.first.return_value = session

        response = svc.get_history(session.session_id, "user@example.com", mock_db)

        assert response.turns[0].resolved_tool_names == ["tool_a", "tool_b"]

    def test_turn_with_no_tool_names_returns_empty_list(self, svc, mock_db):
        turn = _make_turn(role="user", tool_names=None)
        session = _make_session()
        session.turns = [turn]
        mock_db.query.return_value.filter.return_value.first.return_value = session

        response = svc.get_history(session.session_id, "user@example.com", mock_db)

        assert response.turns[0].resolved_tool_names == []

    def test_empty_session_returns_empty_turns(self, svc, mock_db):
        session = _make_session()
        session.turns = []
        mock_db.query.return_value.filter.return_value.first.return_value = session

        response = svc.get_history(session.session_id, "user@example.com", mock_db)

        assert response.turns == []


# ---------------------------------------------------------------------------
# delete_session
# ---------------------------------------------------------------------------


class TestDeleteSession:
    def test_deletes_existing_session(self, svc, mock_db):
        session = _make_session()
        mock_db.query.return_value.filter.return_value.first.return_value = session

        response = svc.delete_session(session.session_id, "user@example.com", mock_db)

        assert response.deleted is True
        assert response.session_id == session.session_id
        mock_db.delete.assert_called_once_with(session)
        mock_db.commit.assert_called_once()

    def test_returns_deleted_false_for_missing_session(self, svc, mock_db):
        mock_db.query.return_value.filter.return_value.first.return_value = None

        response = svc.delete_session("nonexistent", "user@example.com", mock_db)

        assert response.deleted is False
        assert response.session_id == "nonexistent"
        mock_db.delete.assert_not_called()


# ---------------------------------------------------------------------------
# _get_or_create_session
# ---------------------------------------------------------------------------


class TestGetOrCreateSession:
    def test_returns_existing_session_when_found(self, svc, mock_db):
        existing = _make_session()
        mock_db.query.return_value.filter.return_value.first.return_value = existing

        result = svc._get_or_create_session(existing.session_id, "user@example.com", mock_db)

        assert result is existing
        mock_db.add.assert_not_called()

    def test_creates_new_session_when_not_found(self, svc, mock_db):
        mock_db.query.return_value.filter.return_value.first.return_value = None
        mock_db.add = MagicMock()
        mock_db.flush = MagicMock()

        result = svc._get_or_create_session(None, "user@example.com", mock_db)

        assert isinstance(result, ConversationSession)
        assert result.user_email == "user@example.com"
        mock_db.add.assert_called_once_with(result)
        mock_db.flush.assert_called_once()

    def test_creates_new_session_when_session_id_not_found(self, svc, mock_db):
        """Providing a session_id that doesn't exist still creates a new session."""
        mock_db.query.return_value.filter.return_value.first.return_value = None
        mock_db.add = MagicMock()
        mock_db.flush = MagicMock()

        result = svc._get_or_create_session("missing-id", "user@example.com", mock_db)

        assert isinstance(result, ConversationSession)
        mock_db.add.assert_called_once()

    def test_new_session_has_valid_uuid(self, svc, mock_db):
        mock_db.query.return_value.filter.return_value.first.return_value = None
        mock_db.add = MagicMock()
        mock_db.flush = MagicMock()

        result = svc._get_or_create_session(None, "user@example.com", mock_db)

        # Should not raise
        uuid.UUID(result.session_id)

    def test_new_session_has_expires_at(self, svc, mock_db):
        mock_db.query.return_value.filter.return_value.first.return_value = None
        mock_db.add = MagicMock()
        mock_db.flush = MagicMock()

        result = svc._get_or_create_session(None, "user@example.com", mock_db)

        assert result.expires_at > result.created_at
