# -*- coding: utf-8 -*-
# flake8: noqa: DAR101,DAR201
"""Location: ./mcpgateway/graphql/schema.py
Copyright 2025
SPDX-License-Identifier: Apache-2.0

GraphQL schema bootstrap for tool discovery.

This module keeps imports runtime-safe for environments where Strawberry is not
installed yet, while still exposing a real resolver-backed schema when the
GraphQL extra is present.
"""

# Standard
import asyncio
import importlib
import importlib.util
from datetime import datetime, timezone
from typing import Any, AsyncGenerator, Dict, List, Optional, Sequence

# First-Party
from mcpgateway.config import settings

GRAPHQL_AVAILABLE = importlib.util.find_spec("strawberry") is not None


def _resolve_service_result(result: Any) -> tuple[List[Any], Optional[str]]:
    """Normalize service pagination return shape into `(items, next_cursor)`.

    Args:
        result: Service return value (tuple or page dict).

    Returns:
        tuple[List[Any], Optional[str]]: Items and next cursor when available.
    """
    if isinstance(result, tuple) and len(result) == 2:
        items, next_cursor = result
        return list(items), next_cursor

    if isinstance(result, dict):
        items = result.get("data", [])
        links = result.get("links", {})
        next_cursor = links.get("next") if isinstance(links, dict) else None
        return list(items), next_cursor

    return ([], None)


def _safe_capabilities(tags: Any) -> List[str]:
    """Convert mixed tag payload formats into capability names.

    Args:
        tags: Tags as list[str], list[dict], or None.

    Returns:
        List[str]: Normalized capability names.
    """
    if not tags:
        return []

    capabilities: List[str] = []
    for tag in tags:
        if isinstance(tag, str):
            capabilities.append(tag)
        elif isinstance(tag, dict):
            value = tag.get("name") or tag.get("id") or tag.get("label")
            if value:
                capabilities.append(str(value))
    return capabilities


def _to_datetime(value: Any) -> datetime:
    """Convert nullable datetime-like values into a safe datetime.

    Args:
        value: datetime-like value.

    Returns:
        datetime: Parsed datetime or UTC now fallback.
    """
    if isinstance(value, datetime):
        return value
    return datetime.now(timezone.utc)


def _to_server_node(server_obj: Any, server_type: Any) -> Any:
    """Map gateway object to GraphQL Server node.

    Args:
        server_obj: GatewayRead-like object.
        server_type: Runtime GraphQL `Server` type.

    Returns:
        Any: GraphQL Server instance.
    """
    enabled = bool(getattr(server_obj, "enabled", True))
    return server_type(
        id=str(getattr(server_obj, "id", "")),
        name=str(getattr(server_obj, "name", "")),
        url=str(getattr(server_obj, "url", "")),
        description=getattr(server_obj, "description", None),
        status="ACTIVE" if enabled else "INACTIVE",
    )


def _map_tool(item: Any, tool_type: Any, server_type: Any, tool_stats_type: Any) -> Any:
    """Map ToolRead-like object into GraphQL Tool node.

    Args:
        item: ToolRead-like object.
        tool_type: Runtime GraphQL `Tool` type.
        server_type: Runtime GraphQL `Server` type.
        tool_stats_type: Runtime GraphQL `ToolStats` type.

    Returns:
        Any: GraphQL Tool instance.
    """
    server = server_type(
        id=str(getattr(item, "gateway_id", "") or ""),
        name=str(getattr(item, "gateway_slug", "") or "unknown"),
        url=str(getattr(item, "url", "") or ""),
        description=None,
        status="ACTIVE" if bool(getattr(item, "reachable", True)) else "UNREACHABLE",
    )
    execution_count = getattr(item, "execution_count", None)
    stats = tool_stats_type(execution_count=int(execution_count)) if execution_count is not None else None
    return tool_type(
        name=str(getattr(item, "name", "")),
        description=str(getattr(item, "description", "") or ""),
        input_schema=getattr(item, "input_schema", {}) or {},
        server=server,
        capabilities=_safe_capabilities(getattr(item, "tags", [])),
        resources=[],
        version=str(getattr(item, "version", "")) if getattr(item, "version", None) else None,
        deprecated=not bool(getattr(item, "enabled", True)),
        deprecation_notice=None,
        stats=stats,
        updated_at=_to_datetime(getattr(item, "updated_at", None)),
    )


def _map_resource(item: Any, resource_type: Any) -> Any:
    """Map ResourceRead-like object into GraphQL Resource node.

    Args:
        item: ResourceRead-like object.
        resource_type: Runtime GraphQL `Resource` type.

    Returns:
        Any: GraphQL Resource instance.
    """
    return resource_type(
        uri=str(getattr(item, "uri", "")),
        mime_type=getattr(item, "mime_type", None),
        metadata=getattr(item, "meta", None),
        name=getattr(item, "name", None),
        description=getattr(item, "description", None),
        size=getattr(item, "size", None),
        last_modified=_to_datetime(getattr(item, "updated_at", None)),
        tools=[],
    )


def _map_prompt(item: Any, prompt_type: Any, prompt_arg_type: Any) -> Any:
    """Map PromptRead-like object into GraphQL Prompt node.

    Args:
        item: PromptRead-like object.
        prompt_type: Runtime GraphQL `Prompt` type.
        prompt_arg_type: Runtime GraphQL `PromptArgument` type.

    Returns:
        Any: GraphQL Prompt instance.
    """
    arguments: List[Any] = []
    for argument in getattr(item, "arguments", []) or []:
        arguments.append(
            prompt_arg_type(
                name=str(getattr(argument, "name", "")),
                description=getattr(argument, "description", None),
                type=str(getattr(argument, "type", "string")),
                required=bool(getattr(argument, "required", False)),
                default=getattr(argument, "default", None),
            )
        )

    return prompt_type(
        name=str(getattr(item, "name", "")),
        description=str(getattr(item, "description", "") or ""),
        arguments=arguments,
        template=str(getattr(item, "template", "")),
        output_format=None,
    )


def _apply_tool_filters(nodes: List[Any], filter_obj: Any) -> List[Any]:
    """Apply tool filters to mapped GraphQL nodes.

    Args:
        nodes: Tool nodes.
        filter_obj: Tool filter input object.

    Returns:
        List[Any]: Filtered tool nodes.
    """
    filtered = nodes
    if not filter_obj:
        return filtered

    if getattr(filter_obj, "server_id", None):
        filtered = [node for node in filtered if node.server.id == filter_obj.server_id]

    if getattr(filter_obj, "capabilities", None):
        required = {value.lower() for value in filter_obj.capabilities}
        filtered = [node for node in filtered if required.issubset({cap.lower() for cap in node.capabilities})]

    if getattr(filter_obj, "search", None):
        needle = filter_obj.search.lower()
        filtered = [node for node in filtered if needle in node.name.lower() or needle in node.description.lower()]

    status_value = getattr(filter_obj, "status", None)
    if status_value:
        status_name = str(getattr(status_value, "name", status_value)).upper()
        if status_name == "ACTIVE":
            filtered = [node for node in filtered if not node.deprecated]
        elif status_name == "DEPRECATED":
            filtered = [node for node in filtered if node.deprecated]
        elif status_name in {"BETA", "EXPERIMENTAL"}:
            marker = status_name.lower()
            filtered = [node for node in filtered if marker in {cap.lower() for cap in node.capabilities}]

    if not getattr(filter_obj, "include_deprecated", False):
        filtered = [node for node in filtered if not node.deprecated]

    return filtered


def _apply_tool_ordering(nodes: List[Any], order_value: Any) -> List[Any]:
    """Apply tool ordering to mapped GraphQL nodes.

    Args:
        nodes: Tool nodes.
        order_value: Tool ordering enum value.

    Returns:
        List[Any]: Ordered tool nodes.
    """
    if not order_value:
        return nodes

    order_name = str(getattr(order_value, "name", order_value)).upper()

    if order_name == "NAME_ASC":
        return sorted(nodes, key=lambda node: node.name.lower())
    if order_name == "NAME_DESC":
        return sorted(nodes, key=lambda node: node.name.lower(), reverse=True)
    if order_name == "UPDATED_ASC":
        return sorted(nodes, key=lambda node: node.updated_at)
    if order_name == "UPDATED_DESC":
        return sorted(nodes, key=lambda node: node.updated_at, reverse=True)
    if order_name == "POPULARITY_DESC":
        return sorted(nodes, key=lambda node: getattr(getattr(node, "stats", None), "execution_count", 0), reverse=True)

    return nodes


def _normalize_first(first: Optional[int]) -> int:
    """Normalize `first` to a safe pagination size.

    Args:
        first: Requested page size.

    Returns:
        int: Clamped page size within configured limits.
    """
    default_size = int(getattr(settings, "pagination_default_page_size", 20))
    max_size = int(getattr(settings, "pagination_max_page_size", 100))

    if first is None:
        return default_size
    if first < 1:
        return 1
    return min(first, max_size)


def _tool_order_to_service_sort(order_value: Any) -> tuple[str, str]:
    """Map GraphQL `ToolOrderBy` to ToolService sort arguments.

    Args:
        order_value: ToolOrderBy enum value.

    Returns:
        tuple[str, str]: `(sort_by, sort_order)` for ToolService.list_tools.
    """
    order_name = str(getattr(order_value, "name", order_value or "NAME_ASC")).upper()
    mapping: Dict[str, tuple[str, str]] = {
        "NAME_ASC": ("name", "asc"),
        "NAME_DESC": ("name", "desc"),
        # ToolService does not expose updated_at sorting yet; use created_at fallback.
        "UPDATED_ASC": ("created_at", "asc"),
        "UPDATED_DESC": ("created_at", "desc"),
        "POPULARITY_DESC": ("execution_count", "desc"),
    }
    return mapping.get(order_name, ("name", "asc"))


def _paginate_nodes(nodes: List[Any], first: Optional[int], after: Optional[str], cursor_attr: str) -> tuple[List[Any], Optional[str]]:
    """Apply in-memory cursor pagination for GraphQL node lists.

    Args:
        nodes: Ordered nodes to paginate.
        first: Requested page size.
        after: Cursor after which to start page.
        cursor_attr: Node attribute used as cursor value.

    Returns:
        tuple[List[Any], Optional[str]]: Page nodes and next cursor.
    """
    page_size = _normalize_first(first)
    start_index = 0

    if after:
        for index, node in enumerate(nodes):
            if str(getattr(node, cursor_attr, "")) == after:
                start_index = index + 1
                break

    page_nodes = nodes[start_index : start_index + page_size]
    end_index = start_index + len(page_nodes)
    if end_index >= len(nodes) or not page_nodes:
        return page_nodes, None

    next_cursor = str(getattr(page_nodes[-1], cursor_attr, ""))
    return page_nodes, next_cursor


def _cacheable_teams_value(token_teams: Any) -> Any:
    """Normalize token teams into a hashable cache-key component.

    Args:
        token_teams: Team scoping payload from auth context.

    Returns:
        Any: Hashable and deterministic representation for cache keys.
    """
    if token_teams is None:
        return None
    if isinstance(token_teams, list):
        return tuple(token_teams)
    if isinstance(token_teams, set):
        return tuple(sorted(token_teams))
    if isinstance(token_teams, tuple):
        return token_teams
    return str(token_teams)


async def _get_or_set_request_cache(context: Dict[str, Any], namespace: str, key: Any, fetcher: Any) -> Any:
    """Get request-scoped cached value or fetch and store it.

    Args:
        context: GraphQL request context.
        namespace: Cache namespace to avoid key collisions.
        key: Cache key inside the namespace.
        fetcher: Async callable returning the value when cache miss occurs.

    Returns:
        Any: Cached or freshly fetched value.
    """
    cache_root = context.setdefault("_graphql_request_cache", {})
    scoped_cache = cache_root.setdefault(namespace, {})

    if key in scoped_cache:
        return scoped_cache[key]

    if asyncio.iscoroutinefunction(fetcher):
        value = await fetcher()
    else:
        maybe_coroutine = fetcher()
        value = await maybe_coroutine if asyncio.iscoroutine(maybe_coroutine) else maybe_coroutine

    scoped_cache[key] = value
    return value


def _apply_resource_filters(nodes: List[Any], filter_obj: Any) -> List[Any]:
    """Apply resource filters to mapped GraphQL nodes.

    Args:
        nodes: Resource nodes.
        filter_obj: Resource filter input object.

    Returns:
        List[Any]: Filtered resource nodes.
    """
    if not filter_obj or not getattr(filter_obj, "search", None):
        return nodes

    needle = filter_obj.search.lower()
    return [
        node
        for node in nodes
        if needle in (node.name or "").lower() or needle in (node.description or "").lower() or needle in node.uri.lower()
    ]


def _apply_prompt_filters(nodes: List[Any], filter_obj: Any) -> List[Any]:
    """Apply prompt filters to mapped GraphQL nodes.

    Args:
        nodes: Prompt nodes.
        filter_obj: Prompt filter input object.

    Returns:
        List[Any]: Filtered prompt nodes.
    """
    if not filter_obj or not getattr(filter_obj, "search", None):
        return nodes

    needle = filter_obj.search.lower()
    return [node for node in nodes if needle in node.name.lower() or needle in node.description.lower()]


def build_schema() -> Optional[Any]:
    """Build and return a GraphQL schema when Strawberry is available.

    Returns:
        Optional[Any]: A Strawberry schema instance when available, otherwise `None`.
    """
    if not GRAPHQL_AVAILABLE:
        return None

    strawberry = importlib.import_module("strawberry")
    scalars_module = importlib.import_module("strawberry.scalars")
    JSON = getattr(scalars_module, "JSON")

    @strawberry.enum
    class ToolOrderBy:
        """Tool ordering options."""

        NAME_ASC = "NAME_ASC"
        NAME_DESC = "NAME_DESC"
        UPDATED_ASC = "UPDATED_ASC"
        UPDATED_DESC = "UPDATED_DESC"
        POPULARITY_DESC = "POPULARITY_DESC"

    @strawberry.enum
    class ToolStatus:
        """Tool status options for filtering."""

        ACTIVE = "ACTIVE"
        DEPRECATED = "DEPRECATED"
        EXPERIMENTAL = "EXPERIMENTAL"
        BETA = "BETA"

    @strawberry.enum
    class SearchableType:
        """Entity types for search."""

        TOOL = "TOOL"
        RESOURCE = "RESOURCE"
        PROMPT = "PROMPT"

    @strawberry.enum
    class UpdateEventType:
        """Entity update event types."""

        CREATED = "CREATED"
        UPDATED = "UPDATED"
        DELETED = "DELETED"
        STATUS_CHANGED = "STATUS_CHANGED"

    @strawberry.input
    class ToolFilterInput:
        """Tool query filter input."""

        server_id: Optional[str] = strawberry.field(default=None, name="serverId")
        capabilities: Optional[List[str]] = None
        status: Optional[ToolStatus] = None
        search: Optional[str] = None
        include_deprecated: bool = strawberry.field(default=False, name="includeDeprecated")

    @strawberry.input
    class ResourceFilterInput:
        """Resource query filter input."""

        search: Optional[str] = None

    @strawberry.input
    class PromptFilterInput:
        """Prompt query filter input."""

        search: Optional[str] = None

    @strawberry.type
    class PageInfo:
        """Cursor page metadata."""

        has_next_page: bool = strawberry.field(name="hasNextPage")
        end_cursor: Optional[str] = strawberry.field(name="endCursor", default=None)

    @strawberry.type
    class Server:
        """Server node."""

        id: str
        name: str
        url: str
        description: Optional[str]
        status: str

    @strawberry.type
    class ToolStats:
        """Tool stats node."""

        execution_count: int = strawberry.field(name="executionCount")

    @strawberry.type
    class Resource:
        """Resource node."""

        uri: str
        mime_type: Optional[str] = strawberry.field(name="mimeType", default=None)
        metadata: Optional[JSON] = None
        name: Optional[str] = None
        description: Optional[str] = None
        size: Optional[int] = None
        last_modified: Optional[datetime] = strawberry.field(name="lastModified", default=None)
        tools: List["Tool"] = strawberry.field(default_factory=list)

    @strawberry.type
    class PromptArgument:
        """Prompt argument node."""

        name: str
        description: Optional[str]
        type: str
        required: bool
        default: Optional[str]

    @strawberry.type
    class Prompt:
        """Prompt node."""

        name: str
        description: str
        arguments: List[PromptArgument]
        template: str
        output_format: Optional[str] = strawberry.field(name="outputFormat", default=None)

    @strawberry.type
    class Tool:
        """Tool node."""

        name: str
        description: str
        input_schema: JSON = strawberry.field(name="inputSchema")
        server: Server
        capabilities: List[str]
        resources: List[Resource]
        version: Optional[str] = None
        deprecated: bool = False
        deprecation_notice: Optional[str] = strawberry.field(name="deprecationNotice", default=None)
        stats: Optional[ToolStats] = None
        updated_at: datetime = strawberry.field(name="updatedAt")

    SearchResult = strawberry.union("SearchResult", (Tool, Resource, Prompt))

    @strawberry.type
    class SearchFacets:
        """Search facet counts."""

        tools: int
        resources: int
        prompts: int

    @strawberry.type
    class SearchResults:
        """Search result payload."""

        items: List[SearchResult]
        facets: SearchFacets
        total_count: int = strawberry.field(name="totalCount")

    @strawberry.type
    class ToolEdge:
        """Tool edge."""

        node: Tool
        cursor: str

    @strawberry.type
    class ToolConnection:
        """Tool connection."""

        edges: List[ToolEdge]
        page_info: PageInfo = strawberry.field(name="pageInfo")
        total_count: int = strawberry.field(name="totalCount")

    @strawberry.type
    class ResourceEdge:
        """Resource edge."""

        node: Resource
        cursor: str

    @strawberry.type
    class ResourceConnection:
        """Resource connection."""

        edges: List[ResourceEdge]
        page_info: PageInfo = strawberry.field(name="pageInfo")
        total_count: int = strawberry.field(name="totalCount")

    @strawberry.type
    class PromptEdge:
        """Prompt edge."""

        node: Prompt
        cursor: str

    @strawberry.type
    class PromptConnection:
        """Prompt connection."""

        edges: List[PromptEdge]
        page_info: PageInfo = strawberry.field(name="pageInfo")
        total_count: int = strawberry.field(name="totalCount")

    @strawberry.type
    class CapabilityFeatures:
        """Capability feature flags."""

        tools: bool
        resources: bool
        prompts: bool
        subscriptions: bool
        search: bool
        batch_queries: bool = strawberry.field(name="batchQueries")

    @strawberry.type
    class APIVersions:
        """API versions."""

        graphql: str
        rest: str
        jsonrpc: str

    @strawberry.type
    class Capabilities:
        """Capabilities payload."""

        protocol_versions: List[str] = strawberry.field(name="protocolVersions")
        features: CapabilityFeatures
        api_versions: APIVersions = strawberry.field(name="apiVersions")

    @strawberry.type
    class ToolUpdateEvent:
        """Tool subscription payload."""

        event_type: UpdateEventType = strawberry.field(name="eventType")
        tool: Tool
        changes: Optional[List[str]] = None
        server_id: str = strawberry.field(name="serverId")
        timestamp: datetime

    @strawberry.type
    class ResourceUpdateEvent:
        """Resource subscription payload."""

        event_type: UpdateEventType = strawberry.field(name="eventType")
        resource: Resource
        server_id: str = strawberry.field(name="serverId")
        timestamp: datetime

    @strawberry.type
    class ServerStatusEvent:
        """Server status subscription payload."""

        server_id: str = strawberry.field(name="serverId")
        status: str
        timestamp: datetime

    @strawberry.type
    class Query:
        """GraphQL root query type."""

        @strawberry.field
        async def tools(
            self,
            info: Any,
            filter: Optional[ToolFilterInput] = None,
            first: Optional[int] = 20,
            after: Optional[str] = None,
            order_by: Optional[ToolOrderBy] = strawberry.field(default=ToolOrderBy.NAME_ASC, name="orderBy"),
        ) -> ToolConnection:
            """Resolve paginated tools."""
            context: Dict[str, Any] = info.context
            tool_service = context["tool_service"]
            db = context["db"]
            token_teams = context.get("token_teams")
            page_size = _normalize_first(first)
            sort_by, sort_order = _tool_order_to_service_sort(order_by)
            teams_cache_key = _cacheable_teams_value(token_teams)

            requested_server_id = getattr(filter, "server_id", None) if filter else None

            if requested_server_id:
                cache_key = (requested_server_id, teams_cache_key, False)

                async def _fetch_server_tools() -> Any:
                    return await tool_service.list_server_tools(
                        db=db,
                        server_id=requested_server_id,
                        token_teams=token_teams,
                        include_inactive=False,
                    )

                items_raw = await _get_or_set_request_cache(
                    context=context,
                    namespace="list_server_tools",
                    key=cache_key,
                    fetcher=_fetch_server_tools,
                )
                nodes = [_map_tool(item, Tool, Server, ToolStats) for item in items_raw]
                nodes = _apply_tool_filters(nodes, filter)
                nodes = _apply_tool_ordering(nodes, order_by)
                page_nodes, next_cursor = _paginate_nodes(nodes=nodes, first=page_size, after=after, cursor_attr="name")
                edges = [ToolEdge(node=node, cursor=node.name) for node in page_nodes]
                return ToolConnection(
                    edges=edges,
                    page_info=PageInfo(has_next_page=next_cursor is not None, end_cursor=next_cursor),
                    total_count=len(nodes),
                )
            else:
                cache_key = (after, page_size, teams_cache_key, False, sort_by, sort_order)

                async def _fetch_tools_page() -> Any:
                    return await tool_service.list_tools(
                        db=db,
                        cursor=after,
                        limit=page_size,
                        token_teams=token_teams,
                        include_inactive=False,
                        sort_by=sort_by,
                        sort_order=sort_order,
                    )

                items_raw, next_cursor = _resolve_service_result(
                    await _get_or_set_request_cache(
                        context=context,
                        namespace="list_tools",
                        key=cache_key,
                        fetcher=_fetch_tools_page,
                    )
                )

            nodes = [_map_tool(item, Tool, Server, ToolStats) for item in items_raw]
            nodes = _apply_tool_filters(nodes, filter)
            nodes = _apply_tool_ordering(nodes, order_by)

            edges = [ToolEdge(node=node, cursor=node.name) for node in nodes]
            return ToolConnection(
                edges=edges,
                page_info=PageInfo(has_next_page=next_cursor is not None, end_cursor=next_cursor),
                total_count=len(edges),
            )

        @strawberry.field
        async def tool(self, info: Any, name: str, server_id: Optional[str] = strawberry.field(default=None, name="serverId")) -> Optional[Tool]:
            """Resolve a specific tool by name and optional server."""
            context: Dict[str, Any] = info.context
            tool_service = context["tool_service"]
            db = context["db"]
            token_teams = context.get("token_teams")
            teams_cache_key = _cacheable_teams_value(token_teams)

            if server_id:
                cache_key = (server_id, teams_cache_key, True)

                async def _fetch_server_tools() -> Any:
                    return await tool_service.list_server_tools(db=db, server_id=server_id, token_teams=token_teams)

                items_raw = await _get_or_set_request_cache(
                    context=context,
                    namespace="list_server_tools",
                    key=cache_key,
                    fetcher=_fetch_server_tools,
                )
            else:
                cache_key = (None, _normalize_first(200), teams_cache_key, True, "name", "asc")

                async def _fetch_tools_page() -> Any:
                    return await tool_service.list_tools(db=db, limit=_normalize_first(200), token_teams=token_teams)

                items_raw, _ = _resolve_service_result(
                    await _get_or_set_request_cache(
                        context=context,
                        namespace="list_tools",
                        key=cache_key,
                        fetcher=_fetch_tools_page,
                    )
                )

            for item in items_raw:
                if str(getattr(item, "name", "")) == name:
                    return _map_tool(item, Tool, Server, ToolStats)
            return None

        @strawberry.field
        async def resources(
            self,
            info: Any,
            filter: Optional[ResourceFilterInput] = None,
            first: Optional[int] = 20,
            after: Optional[str] = None,
        ) -> ResourceConnection:
            """Resolve paginated resources."""
            context: Dict[str, Any] = info.context
            resource_service = context["resource_service"]
            db = context["db"]
            token_teams = context.get("token_teams")
            page_size = _normalize_first(first)

            items_raw, next_cursor = _resolve_service_result(
                await resource_service.list_resources(
                    db=db,
                    cursor=after,
                    limit=page_size,
                    token_teams=token_teams,
                    include_inactive=False,
                )
            )

            nodes = [_map_resource(item, Resource) for item in items_raw]
            nodes = _apply_resource_filters(nodes, filter)

            edges = [ResourceEdge(node=node, cursor=node.uri) for node in nodes]
            return ResourceConnection(
                edges=edges,
                page_info=PageInfo(has_next_page=next_cursor is not None, end_cursor=next_cursor),
                total_count=len(edges),
            )

        @strawberry.field
        async def prompts(
            self,
            info: Any,
            filter: Optional[PromptFilterInput] = None,
            first: Optional[int] = 20,
            after: Optional[str] = None,
        ) -> PromptConnection:
            """Resolve paginated prompts."""
            context: Dict[str, Any] = info.context
            prompt_service = context["prompt_service"]
            db = context["db"]
            token_teams = context.get("token_teams")
            page_size = _normalize_first(first)

            items_raw, next_cursor = _resolve_service_result(
                await prompt_service.list_prompts(
                    db=db,
                    cursor=after,
                    limit=page_size,
                    token_teams=token_teams,
                    include_inactive=False,
                )
            )

            nodes = [_map_prompt(item, Prompt, PromptArgument) for item in items_raw]
            nodes = _apply_prompt_filters(nodes, filter)

            edges = [PromptEdge(node=node, cursor=node.name) for node in nodes]
            return PromptConnection(
                edges=edges,
                page_info=PageInfo(has_next_page=next_cursor is not None, end_cursor=next_cursor),
                total_count=len(edges),
            )

        @strawberry.field
        async def search(self, info: Any, query: str, types: Optional[List[SearchableType]] = None, limit: int = 10) -> SearchResults:
            """Resolve cross-entity search."""
            requested_types = set(types or [SearchableType.TOOL, SearchableType.RESOURCE, SearchableType.PROMPT])
            needle = query.lower()
            items: List[Any] = []
            tool_count = 0
            resource_count = 0
            prompt_count = 0

            if SearchableType.TOOL in requested_types:
                tools_result = await self.tools(info=info, first=limit)
                tool_items = [edge.node for edge in tools_result.edges if needle in edge.node.name.lower() or needle in edge.node.description.lower()]
                items.extend(tool_items)
                tool_count = len(tool_items)

            if SearchableType.RESOURCE in requested_types and len(items) < limit:
                resources_result = await self.resources(info=info, first=limit)
                resource_items = [edge.node for edge in resources_result.edges if needle in (edge.node.name or "").lower() or needle in edge.node.uri.lower()]
                items.extend(resource_items)
                resource_count = len(resource_items)

            if SearchableType.PROMPT in requested_types and len(items) < limit:
                prompts_result = await self.prompts(info=info, first=limit)
                prompt_items = [edge.node for edge in prompts_result.edges if needle in edge.node.name.lower() or needle in edge.node.description.lower()]
                items.extend(prompt_items)
                prompt_count = len(prompt_items)

            sliced = items[:limit]
            return SearchResults(
                items=sliced,
                facets=SearchFacets(tools=tool_count, resources=resource_count, prompts=prompt_count),
                total_count=len(sliced),
            )

        @strawberry.field
        async def servers(self, info: Any) -> List[Server]:
            """Resolve visible servers from gateway service."""
            context: Dict[str, Any] = info.context
            gateway_service = context["gateway_service"]
            db = context["db"]
            token_teams = context.get("token_teams")

            items_raw, _ = _resolve_service_result(await gateway_service.list_gateways(db=db, limit=100, token_teams=token_teams))
            return [_to_server_node(item, Server) for item in items_raw]

        @strawberry.field
        def capabilities(self) -> Capabilities:
            """Return GraphQL capability metadata."""
            return Capabilities(
                protocol_versions=[str(settings.mcp_protocol_version), "graphql-v1"],
                features=CapabilityFeatures(
                    tools=True,
                    resources=True,
                    prompts=True,
                    subscriptions=True,
                    search=True,
                    batch_queries=True,
                ),
                api_versions=APIVersions(graphql="v1alpha", rest="v1", jsonrpc="2.0"),
            )

    @strawberry.type
    class Subscription:
        """GraphQL root subscription type."""

        @strawberry.subscription
        async def tool_updated(self, info: Any, server_id: Optional[str] = strawberry.field(default=None, name="serverId")) -> AsyncGenerator[ToolUpdateEvent, None]:
            """Emit an initial tool update snapshot for subscription clients."""
            context: Dict[str, Any] = info.context
            tool_service = context["tool_service"]
            db = context["db"]
            token_teams = context.get("token_teams")

            tool_node: Optional[Tool] = None

            try:
                if server_id:
                    tools_raw = await tool_service.list_server_tools(db=db, server_id=server_id, token_teams=token_teams, include_inactive=False)
                else:
                    tools_raw, _ = _resolve_service_result(await tool_service.list_tools(db=db, limit=_normalize_first(1), token_teams=token_teams, include_inactive=False))

                if tools_raw:
                    tool_node = _map_tool(tools_raw[0], Tool, Server, ToolStats)
            except (AttributeError, TypeError, ValueError):
                tool_node = None

            if tool_node is None:
                fallback_server_id = server_id or "unknown"
                fallback_server = Server(id=fallback_server_id, name="unknown", url="", description=None, status="UNKNOWN")
                tool_node = Tool(
                    name="unknown",
                    description="",
                    input_schema={},
                    server=fallback_server,
                    capabilities=[],
                    resources=[],
                    version=None,
                    deprecated=False,
                    deprecation_notice=None,
                    stats=None,
                    updated_at=datetime.now(timezone.utc),
                )

            assert tool_node is not None
            resolved_server_id = server_id or tool_node.server.id or "unknown"
            yield ToolUpdateEvent(
                event_type=UpdateEventType.UPDATED,
                tool=tool_node,
                changes=["initial_snapshot"],
                server_id=resolved_server_id,
                timestamp=datetime.now(timezone.utc),
            )

        @strawberry.subscription
        async def resource_updated(self, info: Any, server_id: Optional[str] = strawberry.field(default=None, name="serverId")) -> AsyncGenerator[ResourceUpdateEvent, None]:
            """Emit an initial resource update snapshot for subscription clients."""
            context: Dict[str, Any] = info.context
            resource_service = context["resource_service"]
            db = context["db"]
            token_teams = context.get("token_teams")

            resource_node: Optional[Resource] = None

            try:
                resources_raw, _ = _resolve_service_result(
                    await resource_service.list_resources(
                        db=db,
                        limit=_normalize_first(1),
                        token_teams=token_teams,
                        include_inactive=False,
                    )
                )
                if resources_raw:
                    resource_node = _map_resource(resources_raw[0], Resource)
            except (AttributeError, TypeError, ValueError):
                resource_node = None

            if resource_node is None:
                resource_node = Resource(
                    uri="mcp://unknown",
                    mime_type=None,
                    metadata=None,
                    name="unknown",
                    description=None,
                    size=None,
                    last_modified=datetime.now(timezone.utc),
                    tools=[],
                )

            yield ResourceUpdateEvent(
                event_type=UpdateEventType.UPDATED,
                resource=resource_node,
                server_id=server_id or "unknown",
                timestamp=datetime.now(timezone.utc),
            )

        @strawberry.subscription
        async def server_status_changed(self, info: Any) -> AsyncGenerator[ServerStatusEvent, None]:
            """Emit an initial server status snapshot for subscription clients."""
            context: Dict[str, Any] = info.context
            gateway_service = context["gateway_service"]
            db = context["db"]
            token_teams = context.get("token_teams")

            server_id = "unknown"
            status_value = "UNKNOWN"

            try:
                servers_raw, _ = _resolve_service_result(await gateway_service.list_gateways(db=db, limit=1, token_teams=token_teams))
                if servers_raw:
                    server_node = _to_server_node(servers_raw[0], Server)
                    server_id = server_node.id or server_id
                    status_value = server_node.status or status_value
            except (AttributeError, TypeError, ValueError):
                pass

            yield ServerStatusEvent(
                server_id=server_id,
                status=status_value,
                timestamp=datetime.now(timezone.utc),
            )

    return strawberry.Schema(query=Query, subscription=Subscription)


__all__: Sequence[str] = ("GRAPHQL_AVAILABLE", "build_schema")
