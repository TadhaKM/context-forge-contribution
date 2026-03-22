# -*- coding: utf-8 -*-
"""Location: ./tests/unit/mcpgateway/db/test_conversation_models.py
Copyright 2025
SPDX-License-Identifier: Apache-2.0

Unit tests for ConversationSession and ConversationTurn ORM models.

Tests verify:
- ConversationSession can be created and persisted
- ConversationTurn can be created and linked to a session
- Relationship between sessions and turns works correctly
- Cascade delete removes associated turns
- __repr__ methods return expected values
"""

# Standard
import uuid
from datetime import timedelta

# Third-Party
import pytest

from mcpgateway.db import ConversationSession, ConversationTurn, utc_now


def test_create_conversation_session(db_session):
    """Test that a ConversationSession can be created and persisted."""
    session = ConversationSession(
        user_email="test@example.com",
        expires_at=utc_now() + timedelta(hours=1),
    )

    db_session.add(session)
    db_session.commit()

    assert session.session_id is not None
    assert isinstance(session.session_id, str)
    assert session.user_email == "test@example.com"


def test_create_conversation_turn(db_session):
    """Test that a ConversationTurn can be created and linked to a session."""
    session = ConversationSession(
        user_email="test@example.com",
        expires_at=utc_now() + timedelta(hours=1),
    )
    db_session.add(session)
    db_session.commit()

    turn = ConversationTurn(
        session_id=session.session_id,
        role="user",
        message="Hello",
    )

    db_session.add(turn)
    db_session.commit()

    assert turn.id is not None
    assert turn.session_id == session.session_id
    assert turn.role == "user"
    assert turn.message == "Hello"


def test_session_turn_relationship(db_session):
    """Test that turns are correctly associated with a session."""
    session = ConversationSession(
        user_email="test@example.com",
        expires_at=utc_now() + timedelta(hours=1),
    )

    turn1 = ConversationTurn(role="user", message="Hi")
    turn2 = ConversationTurn(role="assistant", message="Hello!")

    session.turns.extend([turn1, turn2])

    db_session.add(session)
    db_session.commit()

    db_session.refresh(session)

    assert len(session.turns) == 2
    assert session.turns[0].message == "Hi"
    assert session.turns[1].message == "Hello!"


def test_cascade_delete(db_session):
    """Test that deleting a session deletes its turns (cascade)."""
    session = ConversationSession(
        user_email="test@example.com",
        expires_at=utc_now() + timedelta(hours=1),
    )

    turn = ConversationTurn(role="user", message="Hello")
    session.turns.append(turn)

    db_session.add(session)
    db_session.commit()

    turn_id = turn.id

    db_session.delete(session)
    db_session.commit()

    deleted_turn = db_session.get(ConversationTurn, turn_id)
    assert deleted_turn is None


def test_repr_methods():
    """Test __repr__ outputs for both models."""
    session = ConversationSession(
        session_id=str(uuid.uuid4()),
        user_email="test@example.com",
        expires_at=utc_now(),
    )

    turn = ConversationTurn(
        id=1,
        session_id=session.session_id,
        role="user",
        message="Hello",
    )

    assert "ConversationSession" in repr(session)
    assert session.session_id in repr(session)

    assert "ConversationTurn" in repr(turn)
    assert str(turn.id) in repr(turn)