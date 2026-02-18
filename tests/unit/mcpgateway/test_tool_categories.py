# -*- coding: utf-8 -*-
"""Tests for tool categories endpoint."""

# Standard
from unittest.mock import AsyncMock, MagicMock, patch

# Third-Party
import pytest
from fastapi.testclient import TestClient


@pytest.fixture(scope="module")
def client():
    """Create a TestClient with mocked authentication."""
    # First-Party
    from mcpgateway.main import app
    from mcpgateway.auth import get_current_user
    from mcpgateway.config import settings
    from mcpgateway.middleware.rbac import get_current_user_with_permissions
    from mcpgateway.db import EmailUser

    # Disable auth_required
    original_auth_required = settings.auth_required
    settings.auth_required = False

    # Mock user
    mock_user = EmailUser(
        email="test@example.com",
        full_name="Test User",
        is_admin=False,
        is_active=True,
        auth_provider="test",
    )

    # Mock security_logger
    mock_sec_logger = MagicMock()
    mock_sec_logger.log_authentication_attempt = MagicMock(return_value=None)
    mock_sec_logger.log_security_event = MagicMock(return_value=None)
    sec_patcher = patch("mcpgateway.middleware.auth_middleware.security_logger", mock_sec_logger)
    sec_patcher.start()

    # Override dependencies
    app.dependency_overrides[get_current_user] = lambda credentials=None, db=None: mock_user

    def mock_get_user_with_perms(request=None, credentials=None, jwt_token=None):
        return {"email": "test@example.com", "full_name": "Test User", "is_admin": False, "ip_address": "127.0.0.1", "user_agent": "test"}

    app.dependency_overrides[get_current_user_with_permissions] = mock_get_user_with_perms

    with TestClient(app) as test_client:
        yield test_client

    # Cleanup
    app.dependency_overrides.clear()
    settings.auth_required = original_auth_required
    sec_patcher.stop()


# Categories Endpoint Test
@patch("mcpgateway.main.tool_service.get_tool_categories")
def test_tool_categories_endpoint(mock_get_categories, client):
    # Mock the service to return test data
    mock_get_categories.return_value = (
        ["category1", "category2"],  # categories
        ["tag1", "tag2", "tag3"],     # tags
    )
    
    response = client.get("/tools/categories")

    assert response.status_code == 200

    data = response.json()
    assert "categories" in data
    assert "tags" in data
    assert data["categories"] == ["category1", "category2"]
    assert data["tags"] == ["tag1", "tag2", "tag3"]
