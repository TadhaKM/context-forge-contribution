# -*- coding: utf-8 -*-
"""Chain compiler — transforms templates into executable DAGs.

Copyright 2025
SPDX-License-Identifier: Apache-2.0
"""

from collections import defaultdict, deque
from typing import Any, Dict, List

from mcpgateway.config import settings
from mcpgateway.tool_chains.schemas import (
    CompiledChain,
    CompiledStep,
    ToolChainTemplateDef,
)
from mcpgateway.tool_chains.validator import ToolChainValidator


class CompilationError(Exception):
    """Raised when a template fails to compile."""


class ChainCompiler:
    """Compiles tool chain templates into executable plans."""

    def __init__(self):
        self.validator = ToolChainValidator()

    def compile(
        self,
        template: ToolChainTemplateDef,
        parameter_values: Dict[str, Any],
    ) -> CompiledChain:
        """Compile a template with parameter values into an executable chain.

        Args:
            template: The template definition.
            parameter_values: User-provided parameter values.

        Returns:
            CompiledChain ready for execution.

        Raises:
            CompilationError: If validation or compilation fails.
        """
        # Validate template
        errors = self.validator.validate(template)
        if errors:
            raise CompilationError(f"Template validation failed: {'; '.join(errors)}")

        # Enforce step limit
        if len(template.steps) > settings.tool_chain_max_steps:
            raise CompilationError(
                f"Template has {len(template.steps)} steps, exceeding limit of {settings.tool_chain_max_steps}"
            )

        # Resolve parameters
        resolved_params = self._resolve_parameters(template, parameter_values)

        # Build execution layers
        layers = self._build_execution_layers(template)

        # Compile steps
        compiled_layers: List[List[CompiledStep]] = []
        for layer in layers:
            compiled_layer = []
            for step in layer:
                default_on_error = (
                    template.error_handling.default_on_error
                    if template.error_handling
                    else "fail"
                )
                default_retry = (
                    template.error_handling.default_retry
                    if template.error_handling
                    else None
                )
                compiled_layer.append(
                    CompiledStep(
                        step_id=step.step_id,
                        tool_name=step.tool_name,
                        arguments_template=step.arguments,
                        depends_on=step.depends_on,
                        condition=step.condition,
                        timeout=step.timeout or settings.tool_chain_default_timeout,
                        retry=step.retry or default_retry,
                        on_error=step.on_error if step.on_error != "fail" else default_on_error,
                    )
                )
            compiled_layers.append(compiled_layer)

        return CompiledChain(
            template_name=template.name,
            execution_layers=compiled_layers,
            parameters=resolved_params,
            output_mapping=template.output_mapping,
            error_handling=template.error_handling,
        )

    def _resolve_parameters(
        self,
        template: ToolChainTemplateDef,
        values: Dict[str, Any],
    ) -> Dict[str, Any]:
        """Resolve and validate parameter values against definitions."""
        resolved: Dict[str, Any] = {}

        for param_def in template.parameters:
            if param_def.name in values:
                value = values[param_def.name]
                resolved[param_def.name] = self._coerce_type(param_def.name, value, param_def.type)
            elif param_def.default is not None:
                resolved[param_def.name] = param_def.default
            elif param_def.required:
                raise CompilationError(f"Required parameter '{param_def.name}' not provided")

            # Validate enum constraint
            if param_def.enum and param_def.name in resolved:
                if resolved[param_def.name] not in param_def.enum:
                    raise CompilationError(
                        f"Parameter '{param_def.name}' value '{resolved[param_def.name]}' "
                        f"not in allowed values: {param_def.enum}"
                    )

        return resolved

    def _coerce_type(self, name: str, value: Any, expected_type: str) -> Any:
        """Coerce a value to the expected type."""
        try:
            if expected_type == "string":
                return str(value)
            elif expected_type == "integer":
                return int(value)
            elif expected_type == "float":
                return float(value)
            elif expected_type == "boolean":
                if isinstance(value, str):
                    return value.lower() in ("true", "1", "yes")
                return bool(value)
            elif expected_type == "json":
                return value  # Already parsed
        except (ValueError, TypeError) as e:
            raise CompilationError(f"Parameter '{name}' type error: {e}") from e
        return value

    def _build_execution_layers(
        self, template: ToolChainTemplateDef
    ) -> List[List["ToolChainStepDef"]]:
        """Build execution layers using topological sort.

        Sequential mode: each step in its own layer.
        Parallel mode: all steps in one layer.
        DAG mode: BFS topological sort based on depends_on.
        """
        if template.execution_mode == "sequential":
            return [[step] for step in template.steps]

        if template.execution_mode == "parallel":
            return [list(template.steps)]

        # DAG mode — BFS topological sort
        step_map = {s.step_id: s for s in template.steps}
        in_degree: Dict[str, int] = defaultdict(int)
        dependents: Dict[str, List[str]] = defaultdict(list)

        for sid in step_map:
            in_degree.setdefault(sid, 0)

        for step in template.steps:
            for dep in step.depends_on:
                if dep in step_map:
                    dependents[dep].append(step.step_id)
                    in_degree[step.step_id] += 1

        # BFS by layers
        queue = deque(sid for sid, deg in in_degree.items() if deg == 0)
        layers: List[List] = []

        while queue:
            current_layer_ids = list(queue)
            queue.clear()
            layer = [step_map[sid] for sid in current_layer_ids]
            layers.append(layer)

            for sid in current_layer_ids:
                for dep in dependents.get(sid, []):
                    in_degree[dep] -= 1
                    if in_degree[dep] == 0:
                        queue.append(dep)

        return layers
