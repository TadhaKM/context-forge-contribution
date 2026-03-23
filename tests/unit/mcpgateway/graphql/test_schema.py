# -*- coding: utf-8 -*-
"""Location: ./tests/unit/mcpgateway/graphql/test_schema.py
Copyright 2025
SPDX-License-Identifier: Apache-2.0

Unit tests for GraphQL schema bootstrap.
"""

# Standard
from datetime import datetime
from types import SimpleNamespace

# First-Party
from mcpgateway.graphql.schema import (
    _apply_prompt_filters,
    _apply_resource_filters,
    _apply_tool_filters,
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


def test_apply_tool_filters_by_server_capability_and_search() -> None:
    """Tool filter helper applies server/capability/search/deprecated rules."""
    nodes = [
        SimpleNamespace(
            name="alpha-tool",
            description="does alpha work",
            deprecated=False,
            capabilities=["alpha", "beta"],
            server=SimpleNamespace(id="s1"),
        ),
        SimpleNamespace(
            name="beta-tool",
            description="deprecated beta",
            deprecated=True,
            capabilities=["beta"],
            server=SimpleNamespace(id="s2"),
        ),
    ]
    filter_obj = SimpleNamespace(
        server_id="s1",
        capabilities=["alpha"],
        search="alpha",
        include_deprecated=False,
    )

    filtered = _apply_tool_filters(nodes, filter_obj)
    assert len(filtered) == 1
    assert filtered[0].name == "alpha-tool"


def test_apply_resource_filters_search() -> None:
    """Resource filter helper matches by uri/name/description."""
    nodes = [
        SimpleNamespace(uri="mcp://alpha", name="Alpha Resource", description="first"),
        SimpleNamespace(uri="mcp://beta", name="Beta", description="second"),
    ]
    filter_obj = SimpleNamespace(search="alpha")

    filtered = _apply_resource_filters(nodes, filter_obj)
    assert len(filtered) == 1
    assert filtered[0].uri == "mcp://alpha"


def test_apply_prompt_filters_search() -> None:
    """Prompt filter helper matches by name/description."""
    nodes = [
        SimpleNamespace(name="summarize", description="Summarize text"),
        SimpleNamespace(name="translate", description="Translate content"),
    ]
    filter_obj = SimpleNamespace(search="trans")

    filtered = _apply_prompt_filters(nodes, filter_obj)
    assert len(filtered) == 1
    assert filtered[0].name == "translate"
