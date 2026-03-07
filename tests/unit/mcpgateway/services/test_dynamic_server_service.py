# -*- coding: utf-8 -*-
"""Location: ./tests/unit/mcpgateway/services/test_dynamic_server_service.py
Copyright 2025
SPDX-License-Identifier: Apache-2.0
Authors: Anastasia O Donnell

Unit tests for DynamicServerService CRUD operations.
"""

# Standard
from datetime import datetime, timezone
from unittest.mock import MagicMock, patch

# Third-Party
import pytest
from fastapi import HTTPException

# First-Party
from mcpgateway.schemas import DynamicRuleCreate, DynamicServerCreate, DynamicServerUpdate
from mcpgateway.services.dynamic_server_service import DynamicServerService


NOW = datetime(2024, 1, 1, tzinfo=timezone.utc)


def _make_rule(rule_type="tag", entity_type="tool", value="finance"):
    """Return a mock DbDynamicRule."""
    rule = MagicMock()
    rule.id = "rule-1"
    rule.rule_type = rule_type
    rule.entity_type = entity_type
    rule.value = value
    rule.created_at = NOW
    return rule


def _make_server(name="finance-tools", rules=None):
    """Return a mock DbDynamicServer."""
    server = MagicMock()
    server.id = "server-1"
    server.name = name
    server.description = None
    server.refresh_interval = None
    server.visibility = "public"
    server.created_at = NOW
    server.created_by = "admin@example.com"
    server.rules = rules if rules is not None else []
    return server


@pytest.fixture
def service():
    return DynamicServerService()


@pytest.fixture
def db():
    return MagicMock()


class TestCreateDynamicServer:
    def test_create_dynamic_server(self, service, db):
        """Happy path: server with one rule is created and returned."""
        db.execute.return_value.scalar_one_or_none.return_value = None  # no duplicate
        db.add = MagicMock()
        db.flush = MagicMock()
        db.commit = MagicMock()
        db.refresh = MagicMock()

        data = DynamicServerCreate(
            name="finance-tools",
            rules=[DynamicRuleCreate(rule_type="tag", entity_type="tool", value="finance")],
        )
        user_ctx = {"email": "admin@example.com"}

        with patch.object(service, "_convert_to_read", return_value="server_read") as mock_convert:
            result = service.create_dynamic_server(db, data, user_ctx)

        assert result == "server_read"
        db.add.assert_called()
        db.flush.assert_called_once()
        db.commit.assert_called_once()
        mock_convert.assert_called_once()

    def test_create_duplicate_name_raises_400(self, service, db):
        """Duplicate name within same owner raises HTTPException 400."""
        db.execute.return_value.scalar_one_or_none.return_value = _make_server()
        data = DynamicServerCreate(name="finance-tools", rules=[])
        user_ctx = {"email": "admin@example.com"}

        with pytest.raises(HTTPException) as exc_info:
            service.create_dynamic_server(db, data, user_ctx)

        assert exc_info.value.status_code == 400
        assert "finance-tools" in exc_info.value.detail


class TestListDynamicServers:
    def test_list_dynamic_servers_public_only(self, service, db):
        """token_teams=[] → only public servers returned."""
        server = _make_server()
        db.execute.return_value.scalars.return_value.all.return_value = [server]

        with patch.object(service, "_convert_to_read", return_value="server_read"):
            result = service.list_dynamic_servers(db, token_teams=[])

        assert result == ["server_read"]

    def test_list_dynamic_servers_admin_bypass(self, service, db):
        """token_teams=None → no visibility filter (admin bypass)."""
        db.execute.return_value.scalars.return_value.all.return_value = []

        result = service.list_dynamic_servers(db, token_teams=None)

        assert result == []


class TestGetDynamicServer:
    def test_get_dynamic_server_not_found(self, service, db):
        """Missing server ID raises HTTPException 404."""
        db.execute.return_value.scalar_one_or_none.return_value = None

        with pytest.raises(HTTPException) as exc_info:
            service.get_dynamic_server(db, "missing-id")

        assert exc_info.value.status_code == 404

    def test_get_dynamic_server_found(self, service, db):
        """Existing server is returned as DynamicServerRead."""
        server = _make_server(rules=[_make_rule()])
        db.execute.return_value.scalar_one_or_none.return_value = server

        with patch.object(service, "_convert_to_read", return_value="server_read"):
            result = service.get_dynamic_server(db, "server-1")

        assert result == "server_read"


class TestUpdateDynamicServer:
    def test_update_replaces_rules(self, service, db):
        """Providing rules in update deletes existing and inserts new ones."""
        old_rule = _make_rule(value="old")
        server = _make_server(rules=[old_rule])
        db.execute.return_value.scalar_one_or_none.return_value = server
        db.refresh = MagicMock(side_effect=lambda s: None)

        data = DynamicServerUpdate(
            rules=[DynamicRuleCreate(rule_type="regex", entity_type="resource", value="^new.*")]
        )

        with patch.object(service, "_convert_to_read", return_value="updated_read"):
            with patch("mcpgateway.services.dynamic_server_service.DbDynamicRule"):
                result = service.update_dynamic_server(db, "server-1", data)

        assert result == "updated_read"
        db.delete.assert_called_once_with(old_rule)
        db.flush.assert_called_once()
        db.commit.assert_called_once()

    def test_update_no_rules_leaves_existing(self, service, db):
        """Omitting rules in update leaves existing rules unchanged."""
        server = _make_server(rules=[_make_rule()])
        db.execute.return_value.scalar_one_or_none.return_value = server
        db.refresh = MagicMock(side_effect=lambda s: None)

        data = DynamicServerUpdate(description="new desc")

        with patch.object(service, "_convert_to_read", return_value="updated_read"):
            service.update_dynamic_server(db, "server-1", data)

        db.delete.assert_not_called()
        assert server.description == "new desc"

    def test_update_not_found_raises_404(self, service, db):
        """Missing server ID raises HTTPException 404."""
        db.execute.return_value.scalar_one_or_none.return_value = None

        with pytest.raises(HTTPException) as exc_info:
            service.update_dynamic_server(db, "missing-id", DynamicServerUpdate())

        assert exc_info.value.status_code == 404


class TestDeleteDynamicServer:
    def test_delete_cascades_rules(self, service, db):
        """Deleting a server calls db.delete once and commits."""
        server = _make_server(rules=[_make_rule()])
        db.get.return_value = server

        service.delete_dynamic_server(db, "server-1")

        db.delete.assert_called_once_with(server)
        db.commit.assert_called_once()

    def test_delete_not_found_raises_404(self, service, db):
        """Missing server ID raises HTTPException 404."""
        db.get.return_value = None

        with pytest.raises(HTTPException) as exc_info:
            service.delete_dynamic_server(db, "missing-id")

        assert exc_info.value.status_code == 404
