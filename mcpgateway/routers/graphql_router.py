# -*- coding: utf-8 -*-
"""Location: ./mcpgateway/routers/graphql_router.py
Copyright 2025
SPDX-License-Identifier: Apache-2.0

GraphQL router bootstrap for tool discovery APIs.
"""

# Standard
from typing import Any, Dict, Sequence

# Third-Party
from fastapi import APIRouter, Depends, HTTPException, status
from sqlalchemy.orm import Session

# First-Party
from mcpgateway.db import get_db
from mcpgateway.graphql.schema import build_schema, GRAPHQL_AVAILABLE
from mcpgateway.middleware.rbac import get_current_user_with_permissions
from mcpgateway.services.gateway_service import GatewayService
from mcpgateway.services.logging_service import LoggingService
from mcpgateway.services.prompt_service import PromptService
from mcpgateway.services.resource_service import ResourceService
from mcpgateway.services.tool_service import ToolService

try:
    # Third-Party
    from strawberry.fastapi import GraphQLRouter

    STRAWBERRY_ROUTER_AVAILABLE = True
except ImportError:  # pragma: no cover - depends on optional dependency installation
    GraphQLRouter = None  # type: ignore[assignment]
    STRAWBERRY_ROUTER_AVAILABLE = False


logging_service = LoggingService()
logger = logging_service.get_logger(__name__)

graphql_router = APIRouter(prefix="/graphql", tags=["GraphQL"])


async def graphql_context(
    db: Session = Depends(get_db),
    current_user_ctx: Dict[str, Any] = Depends(get_current_user_with_permissions),
) -> Dict[str, Any]:
    """Construct resolver context with shared service instances.

    Args:
        db: Database session.
        current_user_ctx: Current user context with team scoping and permissions.

    Returns:
        Dict[str, Any]: Context for GraphQL resolvers.
    """
    token_teams = current_user_ctx.get("teams")
    return {
        "db": db,
        "current_user_ctx": current_user_ctx,
        "token_teams": token_teams,
        "tool_service": ToolService(),
        "resource_service": ResourceService(),
        "prompt_service": PromptService(),
        "gateway_service": GatewayService(),
    }


def graphql_runtime_status() -> Dict[str, Any]:
    """Return GraphQL runtime availability and setup hints.

    Returns:
        Dict[str, Any]: Runtime status and installation details.
    """
    ready = GRAPHQL_AVAILABLE and STRAWBERRY_ROUTER_AVAILABLE and build_schema() is not None
    subscription_support = bool(ready)
    return {
        "enabled": ready,
        "strawberryInstalled": GRAPHQL_AVAILABLE and STRAWBERRY_ROUTER_AVAILABLE,
        "endpoint": "/graphql",
        "subscriptionSupport": subscription_support,
        "message": "GraphQL starter is active" if ready else "GraphQL dependency not installed. Add `strawberry-graphql[fastapi]`.",
    }


@graphql_router.get("/health")
async def graphql_health() -> Dict[str, Any]:
    """Health/info endpoint for GraphQL startup status.

    Returns:
        Dict[str, Any]: GraphQL runtime status payload.
    """
    payload = graphql_runtime_status()
    if not payload.get("enabled", False):
        logger.warning("GraphQL health check reports runtime unavailable")
    return payload


async def graphql_not_available() -> None:
    """Raise a 501 when GraphQL dependency is not installed.

    Raises:
        HTTPException: GraphQL not installed in the current runtime environment.
    """
    logger.warning("GraphQL endpoint requested but runtime is unavailable")
    raise HTTPException(
        status_code=status.HTTP_501_NOT_IMPLEMENTED,
        detail="GraphQL runtime is not available. Install `strawberry-graphql[fastapi]` to enable /graphql.",
    )


if GRAPHQL_AVAILABLE and STRAWBERRY_ROUTER_AVAILABLE and build_schema() is not None:
    _schema = build_schema()
    graphql_api_router = GraphQLRouter(
        schema=_schema,
        context_getter=graphql_context,
    )
    graphql_router.include_router(graphql_api_router, prefix="")
    logger.info("GraphQL router enabled at /graphql")
else:

    @graphql_router.get("")
    async def graphql_get_fallback() -> None:
        """Fallback GET endpoint for environments without GraphQL runtime.

        Raises:
            HTTPException: GraphQL runtime not installed.
        """
        await graphql_not_available()

    @graphql_router.post("")
    async def graphql_post_fallback() -> None:
        """Fallback POST endpoint for environments without GraphQL runtime.

        Raises:
            HTTPException: GraphQL runtime not installed.
        """
        await graphql_not_available()


__all__: Sequence[str] = ("graphql_router", "graphql_context", "graphql_runtime_status", "graphql_not_available")
