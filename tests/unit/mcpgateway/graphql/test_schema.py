# -*- coding: utf-8 -*-
"""Location: ./tests/unit/mcpgateway/graphql/test_schema.py
Copyright 2025
SPDX-License-Identifier: Apache-2.0

Unit tests for GraphQL schema bootstrap.
"""

# Standard
from datetime import datetime

# First-Party
from mcpgateway.graphql.schema import (
    _resolve_service_result,
    _safe_capabilities,
    _to_datetime,
    GRAPHQL_AVAILABLE,
    build_schema,
)


def test_build_schema_returns_expected_shape() -> None:
    """Schema builder returns schema when available, else None."""
    schema = build_schema()
    if GRAPHQL_AVAILABLE:
        assert schema is not None
    else:
        assert schema is None


def test_resolve_service_result_with_tuple() -> None:
    """Tuple payload returns items and next cursor directly."""
    items, next_cursor = _resolve_service_result(([1, 2, 3], "abc"))
    assert items == [1, 2, 3]
    assert next_cursor == "abc"


def test_resolve_service_result_with_page_dict() -> None:
    """Page dict payload is normalized into expected tuple format."""
    items, next_cursor = _resolve_service_result({"data": ["x"], "links": {"next": "cursor-2"}})
    assert items == ["x"]
    assert next_cursor == "cursor-2"


def test_safe_capabilities_handles_mixed_tag_formats() -> None:
    """Mixed list formats are normalized to capability string names."""
    names = _safe_capabilities(["alpha", {"name": "beta"}, {"id": "gamma"}, {"label": "delta"}])
    assert names == ["alpha", "beta", "gamma", "delta"]


def test_to_datetime_fallback_now() -> None:
    """Non-datetime inputs are converted to a safe now-like datetime."""
    value = _to_datetime(None)
    assert isinstance(value, datetime)
