# -*- coding: utf-8 -*-
"""Location: ./plugins/crt_router/crt_router.py
Copyright 2025
SPDX-License-Identifier: Apache-2.0

CRT Router Plugin for MCP Gateway.

Provides CRT-based semantic tool routing. This plugin is invoked directly by the
GET /servers/{server_id}/tools endpoint (not via the plugin hook chain) to filter
and rank the tool list by relevance to a given user prompt.

The plugin class registers with the plugin framework for admin UI visibility and
startup pre-warming. The actual routing is performed via rank_tools(), which is
called directly from the endpoint handler.
"""

# Standard
import logging
from typing import Any, Dict, List, Optional, Tuple

# First-Party
from mcpgateway.plugins.framework import (
    Plugin,
    PluginConfig,
)

logger = logging.getLogger(__name__)


class CRTRouterPlugin(Plugin):
    """CRT-based semantic tool router plugin.

    Filters and ranks the tool list by relevance to a user prompt using
    Chinese Remainder Theorem-based Bayesian scoring.

    This plugin does not implement any hook methods. It is invoked directly
    from the API endpoint via rank_tools() and exposes calibration health
    information via get_health().

    The full CRT scoring implementation (Bayesian posterior fusion, calibration
    artifacts) is provided by a separate implementation issue referencing #29.
    This stub returns tools in their existing order with neutral scores, ensuring
    the API extension is functional end-to-end.
    """

    def __init__(self, config: PluginConfig) -> None:
        """Initialize the CRT router plugin.

        Args:
            config: Plugin configuration from config.yaml.
        """
        super().__init__(config)
        self._calibration_path: str = (self._config.config or {}).get("calibration_path", "data/calibration/crt_calibration.json")
        self._default_k: int = int((self._config.config or {}).get("default_k", 10))
        self._default_threshold: float = float((self._config.config or {}).get("default_threshold", 0.0))
        logger.info("CRTRouterPlugin initialized (calibration_path=%s)", self._calibration_path)

    async def initialize(self) -> None:
        """Initialize the plugin and verify calibration path is accessible.

        Logs a warning if the calibration file is not found; does not raise
        so that startup proceeds even when calibration is unavailable.
        """
        import os  # pylint: disable=import-outside-toplevel

        if not os.path.exists(self._calibration_path):
            logger.warning(
                "CRTRouterPlugin: calibration file not found at '%s'. "
                "The router will return unfiltered tool lists until calibration is available.",
                self._calibration_path,
            )
        else:
            logger.info("CRTRouterPlugin: calibration file found at '%s'", self._calibration_path)

    async def shutdown(self) -> None:
        """Shut down the plugin."""
        logger.info("CRTRouterPlugin shutting down")

    async def rank_tools(
        self,
        tools: List[Any],
        prompt: str,
        k: int,
        threshold: float,
        db: Optional[Any] = None,
    ) -> List[Tuple[Any, Dict[str, float]]]:
        """Rank tools by relevance to the given prompt.

        Returns a list of (tool, scores) tuples where scores contains:
            - relevance: float in [0, 1] — higher means more relevant
            - loss:      float in [0, 1] — expected mis-selection cost
            - entropy:   float in bits  — uncertainty of the routing decision

        The list is ordered by relevance descending. Threshold and k filtering
        are applied by the caller (the endpoint handler in main.py).

        Args:
            tools:     The full list of ToolRead objects from list_server_tools().
            prompt:    The natural language prompt from the API caller.
            k:         Maximum number of tools to return.
            threshold: Minimum relevance score to include a tool.
            db:        SQLAlchemy session (used by full CRT implementation for embeddings).

        Returns:
            List of (tool, scores_dict) tuples ordered by relevance descending.
        """
        # Stub implementation: return all tools with neutral scores.
        # The full CRT scoring logic (Bayesian posterior fusion over modular residues)
        # is implemented in a follow-up referencing issue #29.
        logger.debug("CRTRouterPlugin.rank_tools: prompt=%r, k=%d, threshold=%.2f, tools=%d", prompt, k, threshold, len(tools))
        return [(tool, {"relevance": 1.0, "loss": 0.0, "entropy": 0.0}) for tool in tools]

    async def get_health(self) -> Dict[str, Any]:
        """Return calibration and version information for the /router/health endpoint.

        Returns:
            Dictionary with status, version, calibration_checksum, and calibration_state.
        """
        import os  # pylint: disable=import-outside-toplevel

        calibration_available = os.path.exists(self._calibration_path)
        return {
            "status": "healthy" if calibration_available else "degraded",
            "version": "1.0.0",
            "calibration_checksum": "n/a",
            "calibration_state": "available" if calibration_available else "missing",
            "calibration_path": self._calibration_path,
        }
