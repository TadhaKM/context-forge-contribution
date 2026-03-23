# -*- coding: utf-8 -*-
"""Template validation for tool chain definitions.

Copyright 2025
SPDX-License-Identifier: Apache-2.0
"""

import re
from collections import defaultdict, deque
from typing import List, Set

from mcpgateway.tool_chains.schemas import ToolChainTemplateDef

# Regex to find {{reference}} patterns in strings
_REF_PATTERN = re.compile(r"\{\{(\w+(?:\.\w+)*)\}\}")

# Regex to validate semantic versioning
_VERSION_PATTERN = re.compile(r"^\d+\.\d+\.\d+$")


class ToolChainValidator:
    """Validates tool chain template definitions."""

    def validate(self, template: ToolChainTemplateDef) -> List[str]:
        """Validate a template and return a list of error messages (empty = valid)."""
        errors: List[str] = []
        errors.extend(self._check_version_format(template))
        errors.extend(self._check_step_id_uniqueness(template))
        errors.extend(self._check_cycle_detection(template))
        errors.extend(self._check_parameter_references(template))
        errors.extend(self._check_step_references(template))
        errors.extend(self._check_output_mapping(template))
        errors.extend(self._check_depends_on_validity(template))
        return errors

    def _check_version_format(self, template: ToolChainTemplateDef) -> List[str]:
        """Validate version follows semantic versioning (X.Y.Z)."""
        if not _VERSION_PATTERN.match(template.version):
            return [f"Invalid version format '{template.version}'. Expected semantic version (e.g. '1.0.0')"]
        return []

    def _check_step_id_uniqueness(self, template: ToolChainTemplateDef) -> List[str]:
        """Ensure all step IDs are unique."""
        seen: Set[str] = set()
        errors: List[str] = []
        for step in template.steps:
            if step.step_id in seen:
                errors.append(f"Duplicate step_id '{step.step_id}'")
            seen.add(step.step_id)
        return errors

    def _check_cycle_detection(self, template: ToolChainTemplateDef) -> List[str]:
        """Detect cycles in step dependency graph using topological sort."""
        step_ids = {step.step_id for step in template.steps}
        in_degree: dict[str, int] = defaultdict(int)
        dependents: dict[str, list[str]] = defaultdict(list)

        for sid in step_ids:
            in_degree.setdefault(sid, 0)

        for step in template.steps:
            for dep in step.depends_on:
                if dep in step_ids:
                    dependents[dep].append(step.step_id)
                    in_degree[step.step_id] += 1

        queue = deque(sid for sid, deg in in_degree.items() if deg == 0)
        visited = 0
        while queue:
            node = queue.popleft()
            visited += 1
            for dep in dependents.get(node, []):
                in_degree[dep] -= 1
                if in_degree[dep] == 0:
                    queue.append(dep)

        if visited < len(step_ids):
            return ["Circular dependency detected in step depends_on graph"]
        return []

    def _check_parameter_references(self, template: ToolChainTemplateDef) -> List[str]:
        """Verify that {{param_name}} references in step arguments point to declared parameters."""
        param_names = {p.name for p in template.parameters}
        step_ids = {s.step_id for s in template.steps}
        errors: List[str] = []

        for step in template.steps:
            refs = self._extract_references(step.arguments)
            for ref in refs:
                # Simple references (no dot) are parameter refs
                if "." not in ref and ref not in param_names and ref not in step_ids:
                    errors.append(
                        f"Step '{step.step_id}' references undefined parameter '{{{{{ref}}}}}'"
                    )
            # Also check condition references
            if step.condition:
                cond_refs = _REF_PATTERN.findall(step.condition)
                for ref in cond_refs:
                    root = ref.split(".")[0]
                    if root not in param_names and root not in step_ids:
                        errors.append(
                            f"Step '{step.step_id}' condition references undefined '{{{{{ref}}}}}'"
                        )
        return errors

    def _check_step_references(self, template: ToolChainTemplateDef) -> List[str]:
        """Verify that {{step_id.field}} references point to valid steps that precede the current step."""
        step_ids = {s.step_id for s in template.steps}
        errors: List[str] = []

        # For sequential mode, build execution order
        step_order = {step.step_id: i for i, step in enumerate(template.steps)}

        for step in template.steps:
            refs = self._extract_references(step.arguments)
            for ref in refs:
                if "." in ref:
                    ref_step = ref.split(".")[0]
                    if ref_step not in step_ids:
                        errors.append(
                            f"Step '{step.step_id}' references undefined step '{ref_step}' in '{{{{{ref}}}}}'"
                        )
                    elif template.execution_mode == "sequential":
                        # In sequential mode, referenced step must come before
                        if step_order.get(ref_step, -1) >= step_order.get(step.step_id, -1):
                            errors.append(
                                f"Step '{step.step_id}' references step '{ref_step}' which does not execute before it"
                            )
        return errors

    def _check_output_mapping(self, template: ToolChainTemplateDef) -> List[str]:
        """Verify output mapping references point to valid steps."""
        step_ids = {s.step_id for s in template.steps}
        errors: List[str] = []
        for mapping in template.output_mapping:
            if "." in mapping.source:
                ref_step = mapping.source.split(".")[0]
                if ref_step not in step_ids:
                    errors.append(
                        f"Output mapping '{mapping.key}' references undefined step '{ref_step}'"
                    )
            else:
                errors.append(
                    f"Output mapping '{mapping.key}' source '{mapping.source}' must use 'step_id.field' format"
                )
        return errors

    def _check_depends_on_validity(self, template: ToolChainTemplateDef) -> List[str]:
        """Verify depends_on references point to valid step IDs."""
        step_ids = {s.step_id for s in template.steps}
        errors: List[str] = []
        for step in template.steps:
            for dep in step.depends_on:
                if dep not in step_ids:
                    errors.append(
                        f"Step '{step.step_id}' depends_on undefined step '{dep}'"
                    )
                if dep == step.step_id:
                    errors.append(
                        f"Step '{step.step_id}' depends on itself"
                    )
        return errors

    def _extract_references(self, obj: object) -> List[str]:
        """Extract all {{reference}} patterns from a nested dict/list/str."""
        refs: List[str] = []
        if isinstance(obj, str):
            refs.extend(_REF_PATTERN.findall(obj))
        elif isinstance(obj, dict):
            for v in obj.values():
                refs.extend(self._extract_references(v))
        elif isinstance(obj, list):
            for item in obj:
                refs.extend(self._extract_references(item))
        return refs
