# -*- coding: utf-8 -*-
"""Location: ./mcpgateway/plugins/crt_router/__init__.py
Copyright 2025
SPDX-License-Identifier: Apache-2.0

CRT Router plugin — deterministic semantic tool selection via
Chinese Remainder Theorem residue arithmetic.
"""

from mcpgateway.plugins.crt_router.models import CalibrationArtifact, ToolRelevanceScore
from mcpgateway.plugins.crt_router.semantic_router import CRTRouter

__all__ = ["CRTRouter", "CalibrationArtifact", "ToolRelevanceScore"]
