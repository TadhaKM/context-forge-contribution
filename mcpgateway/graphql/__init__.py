# -*- coding: utf-8 -*-
"""Location: ./mcpgateway/graphql/__init__.py
Copyright 2025
SPDX-License-Identifier: Apache-2.0

GraphQL starter package for MCP Gateway.
"""

from mcpgateway.graphql.schema import GRAPHQL_AVAILABLE, build_schema

__all__ = ["GRAPHQL_AVAILABLE", "build_schema"]
