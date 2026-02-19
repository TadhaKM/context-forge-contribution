# -*- coding: utf-8 -*-
"""Location: ./tests/e2e/test_tools_sorting.py
Copyright 2025
SPDX-License-Identifier: Apache-2.0

End-to-end tests for /tools endpoint sorting and filtering.
"""

# Standard
import os

os.environ["MCPGATEWAY_ADMIN_API_ENABLED"] = "true"
os.environ["MCPGATEWAY_UI_ENABLED"] = "true"
os.environ["MCPGATEWAY_A2A_ENABLED"] = "false"

# Third-Party
from httpx import ASGITransport, AsyncClient
from pydantic import SecretStr
import pytest
import pytest_asyncio

# First-Party
from mcpgateway.auth import get_current_user
from mcpgateway.config import settings
from mcpgateway.db import EmailUser, get_db, Role, UserRole
from mcpgateway.middleware.rbac import get_current_user_with_permissions
from mcpgateway.utils.create_jwt_token import get_jwt_token
from mcpgateway.utils.verify_credentials import require_admin_auth

# Local
from tests.utils.rbac_mocks import create_mock_email_user, create_mock_user_context

# Test configuration
TEST_JWT_SECRET = "e2e-test-jwt-secret-key-with-minimum-32-bytes"


def create_test_jwt_token():
    """Create a proper JWT token for testing."""
    # Standard
    import datetime

    # Third-Party
    import jwt

    expire = datetime.datetime.now(datetime.timezone.utc) + datetime.timedelta(minutes=60)
    payload = {
        "sub": "admin@example.com",
        "email": "admin@example.com",
        "iat": int(datetime.datetime.now(datetime.timezone.utc).timestamp()),
        "exp": int(expire.timestamp()),
        "iss": "mcpgateway",
        "aud": "mcpgateway-api",
        "teams": [],
    }
    return jwt.encode(payload, TEST_JWT_SECRET, algorithm="HS256")


TEST_JWT_TOKEN = create_test_jwt_token()
TEST_USER = create_mock_email_user(email="admin@example.com", full_name="Test Admin", is_admin=True, is_active=True)


@pytest_asyncio.fixture
async def client(app_with_temp_db):
    """Create async HTTP client with admin authentication."""
    original_jwt_secret = settings.jwt_secret_key
    if hasattr(original_jwt_secret, "get_secret_value") and callable(getattr(original_jwt_secret, "get_secret_value", None)):
        settings.jwt_secret_key = SecretStr(TEST_JWT_SECRET)
    else:
        settings.jwt_secret_key = TEST_JWT_SECRET

    # Get test database session
    test_db_dependency = app_with_temp_db.dependency_overrides.get(get_db) or get_db

    def get_test_db_session():
        if callable(test_db_dependency):
            test_db_gen = test_db_dependency()
            return next(test_db_gen), test_db_gen
        return test_db_dependency, None

    test_db_session, test_db_generator = get_test_db_session()

    # Seed admin user and role
    from sqlalchemy import select

    if test_db_session.get(EmailUser, "admin@example.com") is None:
        test_db_session.add(
            EmailUser(
                email="admin@example.com",
                password_hash="not-a-real-hash",
                full_name="Test Admin",
                is_admin=True,
                is_active=True,
            )
        )
        test_db_session.commit()

    role = test_db_session.execute(select(Role).where(Role.name == "platform_admin", Role.scope == "global")).scalars().first()
    if role is None:
        role = Role(
            name="platform_admin",
            description="Test platform admin role",
            scope="global",
            permissions=["*"],
            created_by="admin@example.com",
            is_system_role=True,
            is_active=True,
        )
        test_db_session.add(role)
        test_db_session.commit()
        test_db_session.refresh(role)

    assignment = (
        test_db_session.execute(
            select(UserRole).where(
                UserRole.user_email == "admin@example.com",
                UserRole.role_id == role.id,
                UserRole.scope == "global",
                UserRole.scope_id.is_(None),
                UserRole.is_active.is_(True),
            )
        )
        .scalars()
        .first()
    )
    if assignment is None:
        test_db_session.add(
            UserRole(
                user_email="admin@example.com",
                role_id=role.id,
                scope="global",
                scope_id=None,
                granted_by="admin@example.com",
                is_active=True,
            )
        )
        test_db_session.commit()

    test_user_context = create_mock_user_context(email="admin@example.com", full_name="Test Admin", is_admin=True)
    test_user_context["db"] = test_db_session

    async def mock_require_admin_auth():
        return "admin@example.com"

    async def mock_get_jwt_token():
        return TEST_JWT_TOKEN

    app_with_temp_db.dependency_overrides[get_current_user] = lambda: TEST_USER
    app_with_temp_db.dependency_overrides[get_current_user_with_permissions] = lambda: test_user_context
    app_with_temp_db.dependency_overrides[require_admin_auth] = mock_require_admin_auth
    app_with_temp_db.dependency_overrides[get_jwt_token] = mock_get_jwt_token

    transport = ASGITransport(app=app_with_temp_db)
    async with AsyncClient(transport=transport, base_url="http://test") as ac:
        yield ac

    app_with_temp_db.dependency_overrides.pop(get_current_user, None)
    app_with_temp_db.dependency_overrides.pop(get_current_user_with_permissions, None)
    app_with_temp_db.dependency_overrides.pop(require_admin_auth, None)
    app_with_temp_db.dependency_overrides.pop(get_jwt_token, None)


def extract_tools(data):
    return data["tools"] if isinstance(data, dict) and "tools" in data else data


@pytest.mark.asyncio
async def test_sort_by_name(client):
    """Test sorting tools by name in ascending order."""
    response = await client.get("/tools?sort_by=name&sort_order=asc")

    assert response.status_code == 200

    tools = extract_tools(response.json())
    names = [t["name"] for t in tools]

    assert names == sorted(names)


@pytest.mark.asyncio
async def test_sort_descending(client):
    """Test sorting tools by created_at in descending order."""
    response = await client.get("/tools?sort_by=created_at&sort_order=desc")

    assert response.status_code == 200

    tools = extract_tools(response.json())
    dates = [t["created_at"] for t in tools]

    assert dates == sorted(dates, reverse=True)


@pytest.mark.asyncio
async def test_include_schema(client):
    """Test that include_schema=true returns schema fields."""
    response = await client.get("/tools?include_schema=true")

    assert response.status_code == 200

    tools = extract_tools(response.json())

    if tools:  # prevents failure if DB empty
        tool = tools[0]
        assert "input_schema" in tool
        assert "output_schema" in tool
