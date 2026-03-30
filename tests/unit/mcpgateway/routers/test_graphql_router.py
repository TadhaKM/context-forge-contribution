# -*- coding: utf-8 -*-
"""Location: ./tests/unit/mcpgateway/routers/test_graphql_router.py
Copyright 2025
SPDX-License-Identifier: Apache-2.0

Unit tests for GraphQL router bootstrap behavior.
"""

# Standard
from typing import Any

# Third-Party
from fastapi import FastAPI
from fastapi import HTTPException, status
from fastapi.testclient import TestClient
import pytest

# First-Party
import mcpgateway.routers.graphql_router as graphql_router_module
from mcpgateway.routers.graphql_router import graphql_context, graphql_health, graphql_not_available, graphql_router, graphql_runtime_status


class TestGraphqlRouter:
    """Router bootstrap tests for GraphQL endpoint scaffolding."""

    @pytest.mark.asyncio
    async def test_graphql_not_available_raises_501(self) -> None:
        """Fallback endpoint must signal GraphQL is not yet available."""
        with pytest.raises(HTTPException) as exc_info:
            await graphql_not_available()

        assert exc_info.value.status_code == status.HTTP_501_NOT_IMPLEMENTED

    @pytest.mark.asyncio
    async def test_graphql_not_available_logs_warning(self, monkeypatch: pytest.MonkeyPatch) -> None:
        """Unavailable endpoint path emits warning log for observability."""
        messages: list[str] = []

        def _capture_warning(message: str, *args: Any, **kwargs: Any) -> None:
            del args, kwargs
            messages.append(message)

        monkeypatch.setattr(graphql_router_module.logger, "warning", _capture_warning)

        with pytest.raises(HTTPException):
            await graphql_not_available()

        assert any("runtime is unavailable" in message for message in messages)

    def test_graphql_runtime_status_shape(self) -> None:
        """Runtime status helper returns stable response keys."""
        payload = graphql_runtime_status()

        assert "enabled" in payload
        assert "strawberryInstalled" in payload
        assert "subscriptionSupport" in payload
        assert payload["endpoint"] == "/graphql"

    def test_graphql_runtime_status_enabled_sets_subscription_support(self, monkeypatch: pytest.MonkeyPatch) -> None:
        """Runtime status reflects subscription support when GraphQL is ready."""
        monkeypatch.setattr(graphql_router_module, "GRAPHQL_AVAILABLE", True)
        monkeypatch.setattr(graphql_router_module, "STRAWBERRY_ROUTER_AVAILABLE", True)
        monkeypatch.setattr(graphql_router_module, "build_schema", lambda: object())

        payload = graphql_runtime_status()

        assert payload["enabled"] is True
        assert payload["subscriptionSupport"] is True

    @pytest.mark.asyncio
    async def test_graphql_health_logs_warning_when_unavailable(self, monkeypatch: pytest.MonkeyPatch) -> None:
        """Health endpoint logs warning when runtime is not enabled."""
        monkeypatch.setattr(graphql_router_module, "graphql_runtime_status", lambda: {"enabled": False, "endpoint": "/graphql"})
        messages: list[str] = []

        def _capture_warning(message: str, *args: Any, **kwargs: Any) -> None:
            del args, kwargs
            messages.append(message)

        monkeypatch.setattr(graphql_router_module.logger, "warning", _capture_warning)

        payload = await graphql_health()

        assert payload["enabled"] is False
        assert any("health check reports runtime unavailable" in message for message in messages)

    @pytest.mark.asyncio
    async def test_graphql_context_includes_expected_services(self) -> None:
        """GraphQL context builder returns db/user/team and service objects."""
        db = object()
        user_ctx = {"teams": ["team-a"], "email": "user@example.com"}

        context = await graphql_context(db=db, current_user_ctx=user_ctx)

        assert context["db"] is db
        assert context["current_user_ctx"] == user_ctx
        assert context["token_teams"] == ["team-a"]
        assert "tool_service" in context
        assert "resource_service" in context
        assert "prompt_service" in context
        assert "gateway_service" in context

    def test_graphql_health_endpoint_via_fastapi_client(self) -> None:
        """Integration-style check for /graphql/health endpoint wiring."""
        app = FastAPI()
        app.include_router(graphql_router)
        client = TestClient(app)

        response = client.get("/graphql/health")

        assert response.status_code == status.HTTP_200_OK
        payload = response.json()
        assert payload["endpoint"] == "/graphql"

    def test_graphql_fallback_endpoints_return_501_when_runtime_unavailable(self) -> None:
        """Fallback GET/POST /graphql respond 501 when runtime is not enabled."""
        if graphql_router_module.GRAPHQL_AVAILABLE and graphql_router_module.STRAWBERRY_ROUTER_AVAILABLE and graphql_router_module.build_schema() is not None:
            pytest.skip("Fallback routes are unavailable when GraphQL runtime is enabled")

        app = FastAPI()
        app.include_router(graphql_router)
        client = TestClient(app)

        get_response = client.get("/graphql")
        post_response = client.post("/graphql", json={"query": "{ __typename }"})

        assert get_response.status_code == status.HTTP_501_NOT_IMPLEMENTED
        assert post_response.status_code == status.HTTP_501_NOT_IMPLEMENTED
