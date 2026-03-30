# -*- coding: utf-8 -*-
"""Location: ./tests/unit/mcpgateway/graphql/test_schema.py
Copyright 2025
SPDX-License-Identifier: Apache-2.0

Unit tests for GraphQL schema bootstrap.
"""

# Standard
import asyncio
from datetime import datetime
from types import SimpleNamespace

# First-Party
from mcpgateway.graphql.schema import (
    _cacheable_teams_value,
    _get_or_set_request_cache,
    _map_resource,
    _paginate_nodes,
    _normalize_first,
    _apply_tool_ordering,
    _apply_prompt_filters,
    _apply_resource_filters,
    _apply_tool_filters,
    _resolve_service_result,
    _safe_capabilities,
    _tool_order_to_service_sort,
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


def test_apply_tool_filters_status_active_and_deprecated() -> None:
    """Tool status filter supports ACTIVE and DEPRECATED states."""
    nodes = [
        SimpleNamespace(name="active-tool", description="active", deprecated=False, capabilities=["stable"], server=SimpleNamespace(id="s1")),
        SimpleNamespace(name="old-tool", description="deprecated", deprecated=True, capabilities=["legacy"], server=SimpleNamespace(id="s1")),
    ]

    active_filter = SimpleNamespace(server_id=None, capabilities=None, status=SimpleNamespace(name="ACTIVE"), search=None, include_deprecated=True)
    deprecated_filter = SimpleNamespace(server_id=None, capabilities=None, status=SimpleNamespace(name="DEPRECATED"), search=None, include_deprecated=True)

    active_nodes = _apply_tool_filters(nodes, active_filter)
    deprecated_nodes = _apply_tool_filters(nodes, deprecated_filter)

    assert [node.name for node in active_nodes] == ["active-tool"]
    assert [node.name for node in deprecated_nodes] == ["old-tool"]


def test_apply_tool_filters_status_beta_and_experimental() -> None:
    """Tool status filter supports BETA and EXPERIMENTAL via capability tags."""
    nodes = [
        SimpleNamespace(name="beta-tool", description="beta", deprecated=False, capabilities=["beta"], server=SimpleNamespace(id="s1")),
        SimpleNamespace(name="exp-tool", description="exp", deprecated=False, capabilities=["experimental"], server=SimpleNamespace(id="s1")),
    ]

    beta_filter = SimpleNamespace(server_id=None, capabilities=None, status=SimpleNamespace(name="BETA"), search=None, include_deprecated=True)
    exp_filter = SimpleNamespace(server_id=None, capabilities=None, status=SimpleNamespace(name="EXPERIMENTAL"), search=None, include_deprecated=True)

    beta_nodes = _apply_tool_filters(nodes, beta_filter)
    exp_nodes = _apply_tool_filters(nodes, exp_filter)

    assert [node.name for node in beta_nodes] == ["beta-tool"]
    assert [node.name for node in exp_nodes] == ["exp-tool"]


def test_apply_tool_ordering_name_and_popularity() -> None:
    """Tool ordering helper supports name and popularity sorting."""
    nodes = [
        SimpleNamespace(name="zeta", updated_at=datetime(2026, 1, 1), stats=SimpleNamespace(execution_count=3)),
        SimpleNamespace(name="alpha", updated_at=datetime(2026, 1, 2), stats=SimpleNamespace(execution_count=10)),
        SimpleNamespace(name="mid", updated_at=datetime(2026, 1, 3), stats=None),
    ]

    ordered_name = _apply_tool_ordering(nodes, SimpleNamespace(name="NAME_ASC"))
    ordered_popularity = _apply_tool_ordering(nodes, SimpleNamespace(name="POPULARITY_DESC"))

    assert [node.name for node in ordered_name] == ["alpha", "mid", "zeta"]
    assert [node.name for node in ordered_popularity] == ["alpha", "zeta", "mid"]


def test_apply_tool_ordering_updated_desc() -> None:
    """Tool ordering helper supports updated timestamp descending."""
    nodes = [
        SimpleNamespace(name="old", updated_at=datetime(2026, 1, 1), stats=None),
        SimpleNamespace(name="new", updated_at=datetime(2026, 1, 2), stats=None),
    ]

    ordered = _apply_tool_ordering(nodes, SimpleNamespace(name="UPDATED_DESC"))
    assert [node.name for node in ordered] == ["new", "old"]


def test_normalize_first_clamps_values() -> None:
    """Pagination helper clamps values into safe bounds."""
    assert _normalize_first(None) >= 1
    assert _normalize_first(0) == 1
    assert _normalize_first(-10) == 1
    assert _normalize_first(5) == 5


def test_tool_order_to_service_sort_mapping() -> None:
    """Order mapping helper returns expected service sort fields."""
    assert _tool_order_to_service_sort(SimpleNamespace(name="NAME_ASC")) == ("name", "asc")
    assert _tool_order_to_service_sort(SimpleNamespace(name="NAME_DESC")) == ("name", "desc")
    assert _tool_order_to_service_sort(SimpleNamespace(name="POPULARITY_DESC")) == ("execution_count", "desc")
    assert _tool_order_to_service_sort(SimpleNamespace(name="UPDATED_DESC")) == ("created_at", "desc")
    assert _tool_order_to_service_sort(SimpleNamespace(name="UNKNOWN")) == ("name", "asc")


def test_paginate_nodes_first_page_and_next_cursor() -> None:
    """Cursor pagination returns first page and a next cursor when more exist."""
    nodes = [SimpleNamespace(name="a"), SimpleNamespace(name="b"), SimpleNamespace(name="c")]

    page, next_cursor = _paginate_nodes(nodes=nodes, first=2, after=None, cursor_attr="name")

    assert [node.name for node in page] == ["a", "b"]
    assert next_cursor == "b"


def test_paginate_nodes_after_cursor_advances_page() -> None:
    """Cursor pagination starts after matching cursor token."""
    nodes = [SimpleNamespace(name="a"), SimpleNamespace(name="b"), SimpleNamespace(name="c")]

    page, next_cursor = _paginate_nodes(nodes=nodes, first=2, after="b", cursor_attr="name")

    assert [node.name for node in page] == ["c"]
    assert next_cursor is None


def test_paginate_nodes_unknown_after_starts_from_beginning() -> None:
    """Unknown cursor safely falls back to first page behavior."""
    nodes = [SimpleNamespace(name="a"), SimpleNamespace(name="b")]

    page, next_cursor = _paginate_nodes(nodes=nodes, first=1, after="missing", cursor_attr="name")

    assert [node.name for node in page] == ["a"]
    assert next_cursor == "a"


def test_cacheable_teams_value_normalization() -> None:
    """Team scoping values normalize into deterministic cache-key forms."""
    assert _cacheable_teams_value(None) is None
    assert _cacheable_teams_value(["team-a", "team-b"]) == ("team-a", "team-b")
    assert _cacheable_teams_value({"team-b", "team-a"}) == ("team-a", "team-b")
    assert _cacheable_teams_value(("team-a",)) == ("team-a",)


def test_get_or_set_request_cache_uses_cached_value() -> None:
    """Second fetch with same namespace/key returns cached result."""
    context = {}
    calls = {"count": 0}

    async def fetcher() -> str:
        calls["count"] += 1
        return "payload"

    first = asyncio.run(_get_or_set_request_cache(context, "tools", ("k",), fetcher))
    second = asyncio.run(_get_or_set_request_cache(context, "tools", ("k",), fetcher))

    assert first == "payload"
    assert second == "payload"
    assert calls["count"] == 1


def test_get_or_set_request_cache_isolated_by_namespace() -> None:
    """Different namespaces use separate cache buckets."""
    context = {}
    calls = {"count": 0}

    async def fetcher() -> int:
        calls["count"] += 1
        return calls["count"]

    tools_value = asyncio.run(_get_or_set_request_cache(context, "tools", "same-key", fetcher))
    prompts_value = asyncio.run(_get_or_set_request_cache(context, "prompts", "same-key", fetcher))

    assert tools_value == 1
    assert prompts_value == 2


def test_map_resource_includes_tools_field() -> None:
    """Mapped resource nodes include non-null tools list for SDL parity."""
    resource_obj = SimpleNamespace(uri="mcp://docs", mime_type="text/plain", meta=None, name="Docs", description="Docs", size=10, updated_at=datetime(2026, 1, 1))

    mapped = _map_resource(resource_obj, SimpleNamespace)

    assert mapped.tools == []


def test_build_schema_resource_type_includes_tools_field() -> None:
    """Runtime schema exposes Resource.tools as non-null list per SDL contract."""
    if not GRAPHQL_AVAILABLE:
        return

    schema = build_schema()
    assert schema is not None

    schema_sdl = schema.as_str()
    assert "type Resource" in schema_sdl
    assert "tools: [Tool!]!" in schema_sdl


def test_build_schema_includes_subscription_root_and_events() -> None:
    """Generated schema includes subscription root and event payload types."""
    if not GRAPHQL_AVAILABLE:
        return

    schema = build_schema()
    assert schema is not None

    schema_sdl = schema.as_str()
    assert "type Subscription" in schema_sdl
    assert "toolUpdated(" in schema_sdl
    assert "resourceUpdated(" in schema_sdl
    assert "serverStatusChanged" in schema_sdl
    assert "type ToolUpdateEvent" in schema_sdl
    assert "type ResourceUpdateEvent" in schema_sdl
    assert "type ServerStatusEvent" in schema_sdl
    assert "enum UpdateEventType" in schema_sdl


def test_build_schema_capabilities_feature_includes_subscriptions() -> None:
    """Capabilities features in SDL include subscriptions boolean field."""
    if not GRAPHQL_AVAILABLE:
        return

    schema = build_schema()
    assert schema is not None

    schema_sdl = schema.as_str()
    assert "type CapabilityFeatures" in schema_sdl
    assert "subscriptions: Boolean!" in schema_sdl
