# -*- coding: utf-8 -*-
"""Migration guide generation service.

Generates human-readable migration guides for transitioning from a deprecated
tool to a replacement. Guides are produced by LLMProxyService when a configured
model is available; if no LLM is reachable the service falls back to a
structured template derived from the tool schemas. Generated guides are cached
in Redis with a 5-minute TTL.
"""

import json
import logging
from typing import Any, Dict, List, Optional

from sqlalchemy.orm import Session

from mcpgateway.config import settings
from mcpgateway.db import Tool
from mcpgateway.schemas import MigrationGuide
from mcpgateway.utils.redis_client import get_redis_client

logger = logging.getLogger(__name__)

_GUIDE_CACHE_TTL = 300  # 5 minutes


class MigrationGuideService:
    """Generates migration guides using LLM with template fallback.

    Primary path: build a prompt from tool metadata and call
    LLMProxyService.chat_completion(). On any failure or when no LLM model
    is configured the service returns a structured template guide so callers
    always receive a usable result.

    Examples:
        >>> svc = MigrationGuideService()
        >>> isinstance(svc, MigrationGuideService)
        True
    """

    async def generate_guide(
        self,
        db: Session,
        deprecated_tool: Tool,
        replacement_tool: Tool,
        parameter_mapping: Optional[Dict[str, str]] = None,
        missing_features: Optional[List[str]] = None,
    ) -> MigrationGuide:
        """Generate a migration guide from deprecated_tool to replacement_tool.

        Checks Redis cache first. On a miss, attempts LLM generation and falls
        back to a template if the LLM is unavailable or fails.

        Args:
            db: Active SQLAlchemy session (passed to LLMProxyService).
            deprecated_tool: The tool being deprecated.
            replacement_tool: The target replacement tool.
            parameter_mapping: Known old→new parameter name mappings.
            missing_features: Parameters absent in the replacement.

        Returns:
            MigrationGuide with the generated content and supporting metadata.

        Examples:
            >>> import asyncio
            >>> svc = MigrationGuideService()
            >>> # asyncio.run(svc.generate_guide(db, old_tool, new_tool))
            True
        """
        cache_key = f"migration_guide:{deprecated_tool.id}:{replacement_tool.id}"
        mapping = parameter_mapping or {}
        missing = missing_features or []

        # --- Redis cache check ---
        try:
            client = await get_redis_client()
            if client:
                cached = await client.get(cache_key)
                if cached:
                    data = json.loads(cached)
                    return MigrationGuide(**data)
        except Exception as exc:
            logger.debug("Redis cache read failed for migration guide: %s", exc)

        # --- LLM generation ---
        content = await self._try_llm_generation(db, deprecated_tool, replacement_tool, mapping, missing)

        # --- Build examples from parameter mapping ---
        examples = self._build_examples(deprecated_tool, replacement_tool, mapping)

        guide = MigrationGuide(
            deprecated_tool_id=deprecated_tool.id,
            replacement_tool_id=replacement_tool.id,
            content=content,
            examples=examples,
            parameter_mapping=mapping,
        )

        # --- Cache result ---
        try:
            client = await get_redis_client()
            if client:
                await client.set(cache_key, json.dumps(guide.model_dump(), default=str), ex=_GUIDE_CACHE_TTL)
        except Exception as exc:
            logger.debug("Redis cache write failed for migration guide: %s", exc)

        return guide

    async def _try_llm_generation(
        self,
        db: Session,
        deprecated_tool: Tool,
        replacement_tool: Tool,
        mapping: Dict[str, str],
        missing: List[str],
    ) -> str:
        """Attempt to generate a guide using LLMProxyService.

        Returns the LLM-generated text or falls back to _template() on any error.

        Args:
            db: Active SQLAlchemy session.
            deprecated_tool: Source tool being deprecated.
            replacement_tool: Target replacement tool.
            mapping: Known parameter name mappings.
            missing: Parameters not available in the replacement.

        Returns:
            Guide content string.
        """
        try:
            from mcpgateway.services.llm_proxy_service import LLMProxyService  # pylint: disable=import-outside-toplevel
            from mcpgateway.services.llm_provider_service import LLMProviderService  # pylint: disable=import-outside-toplevel

            # Find first available model
            provider_svc = LLMProviderService()
            models, _ = provider_svc.list_models(db, enabled_only=True, page_size=1)
            if not models:
                return self._template(deprecated_tool, replacement_tool, mapping, missing)

            model_ref = str(models[0].id)
            prompt = self._build_prompt(deprecated_tool, replacement_tool, mapping, missing)
            response = await LLMProxyService().chat_completion(
                db=db,
                model_ref=model_ref,
                system_prompt="You are a developer documentation assistant. Write concise migration guides.",
                messages=[{"role": "user", "content": prompt}],
            )
            return response.choices[0].message.content if response.choices else self._template(deprecated_tool, replacement_tool, mapping, missing)
        except Exception as exc:
            logger.warning("LLM guide generation failed, using template: %s", exc)
            return self._template(deprecated_tool, replacement_tool, mapping, missing)

    def _build_prompt(
        self,
        deprecated_tool: Tool,
        replacement_tool: Tool,
        mapping: Dict[str, str],
        missing: List[str],
    ) -> str:
        """Construct the LLM prompt for migration guide generation.

        Args:
            deprecated_tool: Tool being deprecated.
            replacement_tool: Replacement tool.
            mapping: Parameter name mapping.
            missing: Parameters not in replacement.

        Returns:
            Prompt string for the LLM.
        """
        old_params = list((deprecated_tool.input_schema or {}).get("properties", {}).keys())
        new_params = list((replacement_tool.input_schema or {}).get("properties", {}).keys())
        mapping_lines = "\n".join(f"  - {old} → {new}" for old, new in mapping.items()) or "  (none)"
        missing_lines = "\n".join(f"  - {p}" for p in missing) or "  (none)"

        return (
            f"Generate a migration guide for users transitioning from "
            f"'{deprecated_tool.name}' to '{replacement_tool.name}'.\n\n"
            f"Deprecated tool: {deprecated_tool.description or 'No description'}\n"
            f"Parameters: {', '.join(old_params) or 'none'}\n\n"
            f"Replacement tool: {replacement_tool.description or 'No description'}\n"
            f"Parameters: {', '.join(new_params) or 'none'}\n\n"
            f"Parameter renames:\n{mapping_lines}\n\n"
            f"Parameters no longer available:\n{missing_lines}\n\n"
            "Include:\n"
            "1. Summary of key differences\n"
            "2. Step-by-step migration instructions\n"
            "3. Before/after code examples\n"
            "4. Common pitfalls\n"
            "5. Workarounds for missing features"
        )

    def _template(
        self,
        deprecated_tool: Tool,
        replacement_tool: Tool,
        mapping: Dict[str, str],
        missing: List[str],
    ) -> str:
        """Return a structured template guide when LLM is unavailable.

        Args:
            deprecated_tool: Tool being deprecated.
            replacement_tool: Replacement tool.
            mapping: Parameter name mapping.
            missing: Parameters not in replacement.

        Returns:
            Formatted template guide string.
        """
        lines = [
            f"## Migrating from `{deprecated_tool.name}` to `{replacement_tool.name}`",
            "",
            f"**{deprecated_tool.name}** has been deprecated. "
            f"Please migrate to **{replacement_tool.name}**.",
            "",
        ]
        if replacement_tool.description:
            lines += [f"### About `{replacement_tool.name}`", "", replacement_tool.description, ""]
        if mapping:
            lines += ["### Parameter Changes", ""]
            for old, new in mapping.items():
                lines.append(f"- Rename `{old}` → `{new}`")
            lines.append("")
        if missing:
            lines += ["### Removed Parameters", ""]
            for param in missing:
                lines.append(f"- `{param}` is no longer available in the replacement tool.")
            lines.append("")
        lines += [
            "### Next Steps",
            "",
            f"1. Replace all calls to `{deprecated_tool.name}` with `{replacement_tool.name}`.",
            "2. Update parameter names as listed above.",
            "3. Test your workflows against the replacement tool.",
        ]
        return "\n".join(lines)

    def _build_examples(
        self,
        deprecated_tool: Tool,
        replacement_tool: Tool,
        mapping: Dict[str, str],
    ) -> List[Dict[str, Any]]:
        """Build simple before/after invocation examples from the parameter mapping.

        Args:
            deprecated_tool: Tool being deprecated.
            replacement_tool: Replacement tool.
            mapping: Parameter name mappings.

        Returns:
            List of example dicts with ``before`` and ``after`` keys.
        """
        if not mapping:
            return []
        old_params = {k: f"<{k}_value>" for k in mapping}
        new_params = {v: f"<{k}_value>" for k, v in mapping.items()}
        return [
            {
                "description": "Parameter rename example",
                "before": {"tool": deprecated_tool.name, "args": old_params},
                "after": {"tool": replacement_tool.name, "args": new_params},
            }
        ]


_service: Optional[MigrationGuideService] = None


def get_migration_guide_service() -> MigrationGuideService:
    """Return the singleton MigrationGuideService instance.

    Returns:
        MigrationGuideService singleton.

    Examples:
        >>> a = get_migration_guide_service()
        >>> b = get_migration_guide_service()
        >>> a is b
        True
    """
    global _service
    if _service is None:
        _service = MigrationGuideService()
    return _service
