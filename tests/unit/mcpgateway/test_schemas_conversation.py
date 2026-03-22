# -*- coding: utf-8 -*-
"""Location: ./tests/unit/mcpgateway/test_schemas_conversation.py
Copyright 2025
SPDX-License-Identifier: Apache-2.0

Unit tests for the Conversational Discovery Pydantic schemas.
Covers valid construction, defaults, field constraints, and validation errors
for all five models added in the Conversational Discovery Schemas section.
"""

# Standard
from datetime import datetime, timezone

# Third-Party
from pydantic import ValidationError
import pytest

# First-Party
from mcpgateway.schemas import (
    ConversationDeleteResponse,
    ConversationHistoryResponse,
    ConversationMessageRequest,
    ConversationMessageResponse,
    ConversationTurnOut,
)

NOW = datetime(2025, 6, 1, 12, 0, 0, tzinfo=timezone.utc)


class TestConversationMessageRequest:
    """Tests for ConversationMessageRequest."""

    def test_minimal_valid(self):
        """Only required field (message) is supplied; defaults fill the rest."""
        req = ConversationMessageRequest(message="Find JWT tools")
        assert req.message == "Find JWT tools"
        assert req.session_id is None
        assert req.include_suggestions is True
        assert req.max_results == 10

    def test_full_valid(self):
        """All fields supplied explicitly."""
        req = ConversationMessageRequest(
            session_id="sess-abc",
            message="Show charting tools",
            include_suggestions=False,
            max_results=25,
        )
        assert req.session_id == "sess-abc"
        assert req.include_suggestions is False
        assert req.max_results == 25

    def test_message_required(self):
        """Omitting message raises ValidationError."""
        with pytest.raises(ValidationError):
            ConversationMessageRequest()

    def test_max_results_lower_bound(self):
        """max_results must be >= 1."""
        with pytest.raises(ValidationError):
            ConversationMessageRequest(message="x", max_results=0)

    def test_max_results_upper_bound(self):
        """max_results must be <= 50."""
        with pytest.raises(ValidationError):
            ConversationMessageRequest(message="x", max_results=51)

    def test_max_results_boundary_values(self):
        """max_results accepts exactly 1 and exactly 50."""
        assert ConversationMessageRequest(message="x", max_results=1).max_results == 1
        assert ConversationMessageRequest(message="x", max_results=50).max_results == 50


class TestConversationTurnOut:
    """Tests for ConversationTurnOut."""

    def test_user_turn(self):
        """A user turn has an empty resolved_tool_names list."""
        turn = ConversationTurnOut(
            role="user",
            message="Find data tools",
            resolved_tool_names=[],
            timestamp=NOW,
        )
        assert turn.role == "user"
        assert turn.resolved_tool_names == []
        assert turn.timestamp == NOW

    def test_assistant_turn(self):
        """An assistant turn can carry resolved tool names."""
        turn = ConversationTurnOut(
            role="assistant",
            message="Here are the tools",
            resolved_tool_names=["csv_analyzer", "data_visualizer"],
            timestamp=NOW,
        )
        assert turn.role == "assistant"
        assert turn.resolved_tool_names == ["csv_analyzer", "data_visualizer"]

    def test_invalid_role(self):
        """A role other than 'user' or 'assistant' is rejected."""
        with pytest.raises(ValidationError):
            ConversationTurnOut(
                role="admin",
                message="hello",
                resolved_tool_names=[],
                timestamp=NOW,
            )

    def test_missing_required_fields(self):
        """Omitting any required field raises ValidationError."""
        with pytest.raises(ValidationError):
            ConversationTurnOut(role="user", message="hello", resolved_tool_names=[])
        with pytest.raises(ValidationError):
            ConversationTurnOut(role="user", resolved_tool_names=[], timestamp=NOW)


class TestConversationMessageResponse:
    """Tests for ConversationMessageResponse."""

    def test_valid(self):
        """All required fields present — object is constructed correctly."""
        resp = ConversationMessageResponse(
            session_id="sess-xyz",
            tools=[{"name": "jwt_validator", "description": "Validates JWT tokens", "tags": []}],
            suggestions=["Do you need refresh-token support?"],
            refined_query="JWT validation tools",
            turn_number=1,
        )
        assert resp.session_id == "sess-xyz"
        assert len(resp.tools) == 1
        assert resp.turn_number == 1

    def test_empty_tools_and_suggestions(self):
        """Empty lists are valid values for tools and suggestions."""
        resp = ConversationMessageResponse(
            session_id="s",
            tools=[],
            suggestions=[],
            refined_query="nothing matched",
            turn_number=3,
        )
        assert resp.tools == []
        assert resp.suggestions == []

    def test_missing_session_id(self):
        with pytest.raises(ValidationError):
            ConversationMessageResponse(
                tools=[],
                suggestions=[],
                refined_query="q",
                turn_number=1,
            )

    def test_missing_turn_number(self):
        with pytest.raises(ValidationError):
            ConversationMessageResponse(
                session_id="s",
                tools=[],
                suggestions=[],
                refined_query="q",
            )


class TestConversationHistoryResponse:
    """Tests for ConversationHistoryResponse."""

    def _make_turn(self, role="user"):
        return ConversationTurnOut(
            role=role,
            message="hello",
            resolved_tool_names=[],
            timestamp=NOW,
        )

    def test_valid_empty_history(self):
        """A session with no turns yet is valid."""
        resp = ConversationHistoryResponse(
            session_id="s1",
            turns=[],
            created_at=NOW,
            last_accessed=NOW,
        )
        assert resp.session_id == "s1"
        assert resp.turns == []

    def test_valid_with_turns(self):
        """Turns are stored in order."""
        turns = [self._make_turn("user"), self._make_turn("assistant")]
        resp = ConversationHistoryResponse(
            session_id="s2",
            turns=turns,
            created_at=NOW,
            last_accessed=NOW,
        )
        assert len(resp.turns) == 2
        assert resp.turns[0].role == "user"
        assert resp.turns[1].role == "assistant"

    def test_missing_session_id(self):
        with pytest.raises(ValidationError):
            ConversationHistoryResponse(turns=[], created_at=NOW, last_accessed=NOW)

    def test_missing_timestamps(self):
        with pytest.raises(ValidationError):
            ConversationHistoryResponse(session_id="s", turns=[], last_accessed=NOW)
        with pytest.raises(ValidationError):
            ConversationHistoryResponse(session_id="s", turns=[], created_at=NOW)


class TestConversationDeleteResponse:
    """Tests for ConversationDeleteResponse."""

    def test_valid(self):
        resp = ConversationDeleteResponse(session_id="sess-del", deleted=True)
        assert resp.session_id == "sess-del"
        assert resp.deleted is True

    def test_deleted_false(self):
        """deleted=False is a valid value (schema does not constrain it)."""
        resp = ConversationDeleteResponse(session_id="s", deleted=False)
        assert resp.deleted is False

    def test_missing_session_id(self):
        with pytest.raises(ValidationError):
            ConversationDeleteResponse(deleted=True)

    def test_missing_deleted(self):
        with pytest.raises(ValidationError):
            ConversationDeleteResponse(session_id="s")
