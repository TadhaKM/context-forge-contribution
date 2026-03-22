# -*- coding: utf-8 -*-
"""Tool call rewriter service.

Applies the parameter mapping stored in a ToolDeprecation record to rewrite
a deprecated tool invocation into an equivalent call targeting the primary
replacement tool. Pure logic — no database or external service access.
"""

import logging
from typing import Any, Dict, List, Optional

from mcpgateway.db import ToolDeprecation
from mcpgateway.schemas import ToolCallRewriteRequest, ToolCallRewriteResult

logger = logging.getLogger(__name__)


class ToolCallRewriterService:
    """Rewrites deprecated tool calls using the stored parameter mapping.

    Uses the first entry in ``deprecation.replacements`` as the primary target.
    The ``parameter_mapping`` for that replacement tool is applied to rename
    old parameters. Default values declared under the ``_defaults`` key in the
    mapping are injected for new required parameters not present in the original
    call.

    Examples:
        >>> svc = ToolCallRewriterService()
        >>> isinstance(svc, ToolCallRewriterService)
        True
    """

    def rewrite(
        self,
        tool_call: ToolCallRewriteRequest,
        deprecation: ToolDeprecation,
        preview: bool = False,
    ) -> ToolCallRewriteResult:
        """Attempt to rewrite a deprecated tool call.

        Args:
            tool_call: The original invocation of the deprecated tool.
            deprecation: The ToolDeprecation record for the tool.
            preview: If True, status is always "preview" (don't execute).

        Returns:
            ToolCallRewriteResult with the rewritten call and a completion flag.

        Examples:
            >>> svc = ToolCallRewriterService()
            >>> from mcpgateway.schemas import ToolCallRewriteRequest
            >>> req = ToolCallRewriteRequest(tool_id="old", args={"a": 1})
            >>> dep = type("D", (), {
            ...     "replacements": [{"tool_id": "new", "compatibility": "full", "migration_complexity": "low", "missing_features": []}],
            ...     "parameter_mapping": {"new": {"a": "alpha"}},
            ... })()
            >>> result = svc.rewrite(req, dep)
            >>> result.rewritten.tool_id
            'new'
            >>> result.rewritten.args
            {'alpha': 1}
            >>> result.complete
            True
        """
        replacements = deprecation.replacements or []
        if not replacements:
            return ToolCallRewriteResult(
                original=tool_call,
                rewritten=None,
                complete=False,
                unmapped_params=list(tool_call.args.keys()),
                warnings=["No replacement tool defined; cannot rewrite."],
                status="incomplete",
            )

        primary_replacement_id = replacements[0].get("tool_id") if isinstance(replacements[0], dict) else replacements[0].tool_id

        # Retrieve the mapping for the primary replacement
        all_mappings: Dict[str, Dict[str, str]] = deprecation.parameter_mapping or {}
        mapping: Dict[str, str] = all_mappings.get(primary_replacement_id, {})

        # Separate default values from rename mappings
        defaults: Dict[str, Any] = {}
        rename_map: Dict[str, str] = {}
        for old_key, new_key in mapping.items():
            if old_key == "_defaults":
                if isinstance(new_key, dict):
                    defaults.update(new_key)
            else:
                rename_map[old_key] = new_key

        new_args: Dict[str, Any] = {}
        unmapped: List[str] = []
        warnings: List[str] = []

        for old_param, value in tool_call.args.items():
            if old_param in rename_map:
                new_args[rename_map[old_param]] = value
            else:
                # Pass through params that exist as-is (no rename needed)
                new_args[old_param] = value
                if not mapping:
                    pass  # No mapping defined — pass-through is expected
                else:
                    unmapped.append(old_param)

        # Apply defaults for new required params not already set
        for param, default_value in defaults.items():
            if param not in new_args:
                new_args[param] = default_value
                warnings.append(f"Injected default value for new required parameter '{param}'")

        complete = len(unmapped) == 0
        rewritten = ToolCallRewriteRequest(tool_id=primary_replacement_id, args=new_args)

        if preview:
            status = "preview"
        elif complete:
            status = "success"
        else:
            status = "incomplete"

        return ToolCallRewriteResult(
            original=tool_call,
            rewritten=rewritten,
            complete=complete,
            unmapped_params=unmapped,
            warnings=warnings,
            status=status,
        )


_service: Optional[ToolCallRewriterService] = None


def get_tool_call_rewriter_service() -> ToolCallRewriterService:
    """Return the singleton ToolCallRewriterService instance.

    Returns:
        ToolCallRewriterService singleton.

    Examples:
        >>> a = get_tool_call_rewriter_service()
        >>> b = get_tool_call_rewriter_service()
        >>> a is b
        True
    """
    global _service
    if _service is None:
        _service = ToolCallRewriterService()
    return _service
