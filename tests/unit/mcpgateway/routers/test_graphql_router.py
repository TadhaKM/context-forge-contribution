# -*- coding: utf-8 -*-
"""Location: ./tests/unit/mcpgateway/routers/test_graphql_router.py
Copyright 2025
SPDX-License-Identifier: Apache-2.0

Unit tests for GraphQL router bootstrap behavior.
"""

# Third-Party
from fastapi import HTTPException, status
import pytest

# First-Party
from mcpgateway.routers.graphql_router import graphql_not_available, graphql_runtime_status


class TestGraphqlRouter:
    """Router bootstrap tests for GraphQL endpoint scaffolding."""

    @pytest.mark.asyncio
    async def test_graphql_not_available_raises_501(self) -> None:
        """Fallback endpoint must signal GraphQL is not yet available."""
        with pytest.raises(HTTPException) as exc_info:
            await graphql_not_available()

        assert exc_info.value.status_code == status.HTTP_501_NOT_IMPLEMENTED

    def test_graphql_runtime_status_shape(self) -> None:
        """Runtime status helper returns stable response keys."""
        payload = graphql_runtime_status()

        assert "enabled" in payload
        assert "strawberryInstalled" in payload
        assert payload["endpoint"] == "/graphql"
