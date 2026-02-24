# -*- coding: utf-8 -*-
"""Location: ./plugins/crt_router/crt_router.py
Copyright 2025
SPDX-License-Identifier: Apache-2.0

CRT (Chinese Remainder Theorem) based semantic tool router plugin.

This plugin implements a two-phase routing algorithm:
1. CRT Pre-filtering: Use modular arithmetic to filter incompatible tools
2. Semantic Ranking: Apply embedding-based similarity on filtered subset
"""

from typing import Optional
from pydantic import BaseModel, Field

from mcpgateway.plugins.framework import (
    Plugin,
    PluginConfig,
    PluginContext,
    ToolPreInvokePayload,
    ToolPreInvokeResult,
)
from plugins.crt_router.semantic_router import CRTRouter


class CRTRouterConfig(BaseModel):
    """Configuration for CRT Router plugin."""
    calibration_path: str = Field(
        default="data/calibration/crt_model.json",
        description="Path to calibration artifacts"
    )
    default_k: int = Field(default=10, description="Default top-K tools to expose")
    default_threshold: float = Field(
        default=0.72,
        description="Default relevance threshold"
    )
    cache_enabled: bool = Field(default=True, description="Enable routing cache")


class CRTRouterPlugin(Plugin):
    """CRT (Chinese Remainder Theorem) based semantic tool router for MCP Gateway.
    
    Implements efficient tool routing using a two-phase algorithm:
    - Phase 1: CRT pre-filtering eliminates 70-90% of incompatible tools via modular arithmetic
    - Phase 2: Semantic ranking scores remaining tools using embedding similarity
    
    Requires calibration artifacts with prime_list, difficulty_bins, success_tables,
    and tool_embeddings.
    """

    def __init__(self, config: PluginConfig) -> None:
        super().__init__(config)
        self._cfg = CRTRouterConfig(**(config.config or {}))
        self._router: Optional[CRTRouter] = None

    async def initialize(self) -> None:
        """Initialize CRT router with calibration data."""
        self._router = CRTRouter(
            calibration_path=self._cfg.calibration_path,
            cache_enabled=self._cfg.cache_enabled
        )
        await self._router.load_calibration()

    async def tool_pre_invoke(
        self,
        payload: ToolPreInvokePayload,
        context: PluginContext
    ) -> ToolPreInvokeResult:
        """Filter and rank tools using CRT pre-filtering + semantic similarity.
        
        This hook intercepts tool invocations to apply intelligent routing:
        1. CRT Phase: Filter tools based on capability matching via modular arithmetic
        2. Semantic Phase: Rank filtered tools by embedding similarity to query
        3. Return top-k tools above calibrated threshold
        
        Currently a placeholder returning continue_processing=True (pass-through).
        Full CRT routing logic will be implemented in Issue 2.
        """
        # TODO (Issue 2): Implement CRT-based tool filtering
        # 1. Extract query from payload
        # 2. Call self._router.route(query, available_tools, k, threshold)
        # 3. Update payload with filtered/ranked tools
        # 4. Return result with modified_tools or continue_processing decision
        return ToolPreInvokeResult(continue_processing=True)
