# -*- coding: utf-8 -*-
"""Location: ./plugins/crt_router/crt_router.py
Copyright 2025
SPDX-License-Identifier: Apache-2.0

CRT (Chinese Remainder Theorem) based semantic tool router plugin.

This plugin implements a two-phase routing algorithm:
1. CRT Pre-filtering: Use modular arithmetic to filter incompatible tools
2. Semantic Ranking: Apply embedding-based similarity on filtered subset
"""

import logging
from typing import Optional
from pydantic import BaseModel, Field

from mcpgateway.plugins.framework import (
    Plugin,
    PluginConfig,
    PluginContext,
    PluginViolation,
    ToolPreInvokePayload,
    ToolPreInvokeResult,
)
from mcpgateway.services.embedding_service import EmbeddingService
from plugins.crt_router.semantic_router import CRTRouter

logger = logging.getLogger(__name__)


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
        self._embedding_service: Optional[EmbeddingService] = None

    async def initialize(self) -> None:
        """Initialize CRT router with calibration data from JSON file."""
        try:
            self._router = CRTRouter.from_json(self._cfg.calibration_path)
        except FileNotFoundError:
            # Calibration file not found - instantiate with empty tool set as fallback
            self._router = CRTRouter.from_tool_embeddings({})
            logger.warning(
                "Calibration file not found at %s - CRT router initialized with empty tool set",
                self._cfg.calibration_path
            )
        
        # Embedding service is initialized lazily on first use (see _ensure_embedding_service)
        self._embedding_service = EmbeddingService()
    
    async def _ensure_embedding_service(self) -> bool:
        """Ensure embedding service is initialized. Returns True if ready, False otherwise.
        
        This lazy initialization allows the plugin to be registered without requiring
        langchain-openai dependencies until the hook is actually invoked.
        """
        if not self._embedding_service:
            return False
            
        # Check if already initialized
        if hasattr(self._embedding_service, '_initialized') and self._embedding_service._initialized:
            return True
            
        try:
            await self._embedding_service.initialize()
            return True
        except ImportError as e:
            logger.warning(
                "CRT router embedding service unavailable: %s - plugin will passthrough",
                str(e)
            )
            return False
        except Exception as e:
            logger.error(
                "Failed to initialize embedding service: %s - plugin will passthrough",
                str(e),
                exc_info=True
            )
            return False

    async def tool_pre_invoke(
        self,
        payload: ToolPreInvokePayload,
        context: PluginContext
    ) -> ToolPreInvokeResult:
        """Filter and rank tools using CRT pre-filtering + semantic similarity.
        
        This hook intercepts tool invocations to apply intelligent routing:
        1. Extract query from payload.args['query']
        2. Generate query embedding using EmbeddingService
        3. CRT Phase: Filter tools based on capability matching via modular arithmetic
        4. Semantic Phase: Rank filtered tools by embedding similarity to query
        5. Validate that the invoked tool (payload.name) is in the top-k ranked tools
        6. Block invocation if tool is not relevant (not in top-k or below threshold)
        
        Args:
            payload: Tool invocation payload containing tool name and arguments
            context: Plugin execution context
            
        Returns:
            ToolPreInvokeResult with continue_processing=True if tool is relevant,
            or continue_processing=False with violation if tool should be blocked
        """
        # Early return if router not initialized
        if not self._router:
            logger.warning("CRT router not initialized - allowing invocation")
            return ToolPreInvokeResult(continue_processing=True)
        
        # Ensure embedding service is ready (lazy initialization)
        if not await self._ensure_embedding_service():
            logger.debug("CRT router embedding service unavailable - allowing invocation")
            return ToolPreInvokeResult(continue_processing=True)
        
        # Extract query from payload.args
        if not payload.args:
            logger.debug("No args in payload - allowing invocation")
            return ToolPreInvokeResult(continue_processing=True)
            
        query = payload.args.get("query")
        if not query or not isinstance(query, str):
            # No query provided - allow invocation (not a routing decision)
            logger.debug("No 'query' key in payload.args - allowing invocation")
            return ToolPreInvokeResult(continue_processing=True)
        
        try:
            # Generate query embedding
            query_embedding = await self._embedding_service.embed_query(query)
            
            # Rank tools using CRT router
            ranked_tools = self._router.rank_tools(
                prompt_embedding=query_embedding,
                available_tools=None,  # Consider all calibrated tools
                k=self._cfg.default_k,
                threshold=self._cfg.default_threshold
            )
            
            # Check if invoked tool is in the ranked results
            tool_names = [result.tool_name for result in ranked_tools]
            
            if payload.name in tool_names:
                # Tool is relevant - find its rank and score
                tool_result = next((r for r in ranked_tools if r.tool_name == payload.name), None)
                logger.info(
                    "CRT router allowed tool '%s' - rank %d/%d, relevance %.3f",
                    payload.name,
                    tool_result.rank if tool_result else 0,
                    len(ranked_tools),
                    tool_result.relevance_score if tool_result else 0.0
                )
                return ToolPreInvokeResult(
                    continue_processing=True,
                    metadata={
                        "crt_router_rank": tool_result.rank if tool_result else 0,
                        "crt_router_relevance": tool_result.relevance_score if tool_result else 0.0,
                        "crt_router_total_tools": len(ranked_tools)
                    }
                )
            else:
                # Tool not in top-k or below threshold - block invocation
                logger.warning(
                    "CRT router blocked tool '%s' - not in top-%d relevant tools (threshold %.3f)",
                    payload.name,
                    self._cfg.default_k,
                    self._cfg.default_threshold
                )
                return ToolPreInvokeResult(
                    continue_processing=False,
                    violation=PluginViolation(
                        reason="Tool not relevant for query",
                        description=f"Tool '{payload.name}' is not in the top-{self._cfg.default_k} "
                                  f"relevant tools for the query. CRT router suggests: "
                                  f"{', '.join(tool_names[:3])}",
                        code="CRT_ROUTER_TOOL_NOT_RELEVANT",
                        details={
                            "invoked_tool": payload.name,
                            "suggested_tools": tool_names[:3],
                            "top_k": self._cfg.default_k,
                            "threshold": self._cfg.default_threshold
                        }
                    )
                )
                
        except Exception as e:
            # Log error but allow invocation to proceed (fail-safe behavior)
            logger.error(
                "CRT router error during tool evaluation for '%s': %s - allowing invocation",
                payload.name,
                str(e),
                exc_info=True
            )
            return ToolPreInvokeResult(continue_processing=True)
