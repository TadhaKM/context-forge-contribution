# -*- coding: utf-8 -*-
"""Tool generator for load testing."""

import random
import uuid
from datetime import datetime
from typing import Generator, List

from mcpgateway.db import Tool

from ..utils.distributions import exponential_decay_temporal, normal_distribution
from .base import BaseGenerator


class ToolGenerator(BaseGenerator):
    """Generate Tool records with realistic distribution."""

    def get_count(self) -> int:
        """Get total number of tools to generate."""
        gateway_count = self.get_scale_config("gateways", 100)
        avg_tools = self.get_scale_config("tools_per_gateway_avg", 50)
        return int(gateway_count * avg_tools)

    def get_dependencies(self) -> List[str]:
        """Tools depend on gateways."""
        return ["GatewayGenerator"]

    def generate(self) -> Generator[Tool, None, None]:
        """Generate tool records.

        Yields:
            Tool instances
        """
        from sqlalchemy import text

        gateway_count = self.get_scale_config("gateways", 100)
        min_tools = self.get_scale_config("tools_per_gateway_min", 10)
        max_tools = self.get_scale_config("tools_per_gateway_max", 100)
        avg_tools = self.get_scale_config("tools_per_gateway_avg", 50)
        enabled_percent = self.get_scale_config("tools_enabled_percent", 95)

        # Fetch actual gateway IDs from database
        result = self.db.execute(text("SELECT id FROM gateways ORDER BY created_at"))
        gateway_ids = [row[0] for row in result.fetchall()]

        if not gateway_ids:
            self.logger.warning("No gateways found - cannot generate tools")
            return

        # Get temporal distribution
        start_date = datetime.fromisoformat(self.config.get("temporal", {}).get("start_date", "2023-01-01"))
        end_date = datetime.fromisoformat(self.config.get("temporal", {}).get("end_date", datetime.now().isoformat()))
        recent_percent = self.config.get("temporal", {}).get("recent_data_percent", 80) / 100

        # Tools per gateway distribution
        tools_per_gateway = normal_distribution(len(gateway_ids), min_tools, max_tools, avg_tools)
        total_tools = sum(tools_per_gateway)

        timestamps = exponential_decay_temporal(total_tools, start_date, end_date, recent_percent)

        tool_idx = 0

        # Common tool names
        tool_names = [
            "list_files", "read_file", "write_file", "search", "query",
            "analyze", "transform", "validate", "process", "execute",
            "get_data", "set_data", "create", "update", "delete"
        ]

        for gateway_i, gateway_id in enumerate(gateway_ids):
            if gateway_i >= len(tools_per_gateway):
                break

            num_tools = tools_per_gateway[gateway_i]

            for j in range(num_tools):
                if tool_idx >= len(timestamps):
                    break

                # Make tool name globally unique by including gateway index
                tool_name = f"{random.choice(tool_names)}_{gateway_i+1}_{j+1}"
                url = f"https://gateway-{gateway_i+1}.example.com/{tool_name}"

                tool = Tool(
                    id=str(uuid.uuid4()),
                    name=tool_name,  # Globally unique name
                    original_name=tool_name,
                    custom_name=tool_name,
                    custom_name_slug=tool_name.lower().replace("_", "-"),
                    url=url,
                    description=self.faker.sentence(),
                    gateway_id=gateway_id,
                    created_by=f"user{random.randint(1, self.get_scale_config('users', 100))}@{self.email_domain}",
                    enabled=random.random() < (enabled_percent / 100),
                    reachable=random.choice([True, True, True, False]),
                    integration_type="MCP",
                    request_type="POST",
                    jsonpath_filter="$",
                    input_schema={
                        "type": "object",
                        "properties": {
                            "input": {"type": "string"}
                        }
                    },
                    annotations={},
                    tags=[],
                    version=1,
                    visibility=random.choice(["public", "private", "team"]),
                    created_at=timestamps[tool_idx],
                    updated_at=timestamps[tool_idx],
                )

                tool_idx += 1
                yield tool





def _tool_has_attr(attr: str) -> bool:
    """Check Tool model supports optional catalog fields."""
    return hasattr(Tool, attr)


# Sorting configuration
_CATALOG_SORT_FIELDS = {
    "name": Tool.name,
    "created_at": Tool.created_at,
}
if _tool_has_attr("execution_count"):
    _CATALOG_SORT_FIELDS["execution_count"] = Tool.execution_count


# Scope filtering helper
def _apply_scope_filter(query, actor_scope: str):
    """Applies visibility rules based on actor scope."""
    if actor_scope == "public_user":
        query = query.filter(Tool.visibility == "public")
    elif actor_scope == "team_user":
        query = query.filter(Tool.visibility.in_(["public", "team"]))
    # internal_admin → full access
    return query


def _scope_visibility_sql(actor_scope: str) -> str:
    """SQL fragment used for aggregation queries."""
    if actor_scope == "public_user":
        return "AND t.visibility = 'public'"
    elif actor_scope == "team_user":
        return "AND t.visibility IN ('public','team')"
    return ""


# list_tools
def list_tools(
    db: Session,
    *,
    page: int = 1,
    page_size: int = 20,
    sort_by: str = "name",
    sort_order: str = "asc",
    category: Optional[str] = None,
    tag: Optional[str] = None,
    server: Optional[str] = None,
    actor_scope: str = "public_user",
    include_schema: bool = False,
) -> Dict[str, Any]:
    """Paginated catalog browsing with sorting + filters."""

    query = db.query(Tool).filter(Tool.enabled == True)

    # Apply filters
    if category and _tool_has_attr("category"):
        query = query.filter(Tool.category == category)
    if tag and _tool_has_attr("tags"):
        query = query.filter(Tool.tags.any(tag))
    if server and _tool_has_attr("server"):
        query = query.filter(Tool.server == server)

    # Scope gate
    query = _apply_scope_filter(query, actor_scope)

    # Sorting
    if sort_by not in _CATALOG_SORT_FIELDS:
        sort_by = "name"
    column = _CATALOG_SORT_FIELDS[sort_by]
    query = query.order_by(column.desc() if sort_order.lower() == "desc" else column.asc())

    # Pagination
    page = max(page, 1)
    page_size = max(page_size, 1)
    total = query.count()
    offset = (page - 1) * page_size
    tools = query.offset(offset).limit(page_size).all()

    # Serialization
    items = []
    for tool in tools:
        item = {
            "name": tool.name,
            "description": tool.description,
            "created_at": tool.created_at,
        }
        if _tool_has_attr("category"):
            item["category"] = getattr(tool, "category", None)
        if _tool_has_attr("tags"):
            item["tags"] = getattr(tool, "tags", [])
        if _tool_has_attr("server"):
            item["server"] = getattr(tool, "server", None)
        if _tool_has_attr("execution_count"):
            item["execution_count"] = getattr(tool, "execution_count", 0)
        if include_schema:
            if _tool_has_attr("input_schema"):
                item["input_schema"] = getattr(tool, "input_schema", None)
            if _tool_has_attr("output_schema"):
                item["output_schema"] = getattr(tool, "output_schema", None)
        items.append(item)

    total_pages = math.ceil(total / page_size) if page_size else 1

    return {
        "items": items,
        "pagination": {
            "page": page,
            "page_size": page_size,
            "total_items": total,
            "total_pages": total_pages,
        },
    }


# get_tool_categories
def get_tool_categories(
    db: Session,
    *,
    actor_scope: str = "public_user",
    include_servers: bool = False,
) -> Dict[str, Any]:
    """Returns category counts, tag frequencies, and optional server aggregation."""

    visibility_filter = _scope_visibility_sql(actor_scope)
    category_sql = "t.integration_type" if not _tool_has_attr("category") else "t.category"

    # Category aggregation
    category_counts = db.execute(text(f"""
        SELECT {category_sql}, COUNT(*) AS count
        FROM tools t
        WHERE t.enabled = true
        {visibility_filter}
        GROUP BY {category_sql}
        ORDER BY count DESC
    """)).fetchall()

    # Tag aggregation
    tag_counts = db.execute(text(f"""
        SELECT tag, COUNT(*)
        FROM tools t,
        LATERAL unnest(t.tags) AS tag
        WHERE t.enabled = true
        {visibility_filter}
        GROUP BY tag
        ORDER BY COUNT(*) DESC
    """)).fetchall()

    result = {
        "categories": [{"name": row[0], "count": row[1]} for row in category_counts],
        "tags": [{"tag": row[0], "count": row[1]} for row in tag_counts],
    }

    # Optional server aggregation
    if include_servers and _tool_has_attr("server"):
        server_counts = db.execute(text(f"""
            SELECT t.server, COUNT(*)
            FROM tools t
            WHERE t.enabled = true
            {visibility_filter}
            GROUP BY t.server
            ORDER BY COUNT(*) DESC
        """)).fetchall()
        result["servers"] = [{"server": row[0], "count": row[1]} for row in server_counts]

    return result