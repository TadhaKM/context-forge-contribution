# -*- coding: utf-8 -*-
"""Chain executor — runs compiled tool chains through the tool gateway.

Copyright 2025
SPDX-License-Identifier: Apache-2.0
"""

import asyncio
import logging
import re
import time
import uuid
from datetime import datetime, timezone
from typing import Any, Dict, List, Optional

from mcpgateway.config import settings
from mcpgateway.tool_chains.schemas import (
    ChainExecutionResult,
    CompiledChain,
    CompiledStep,
    StepResult,
    ToolChainOutputMapping,
)

logger = logging.getLogger(__name__)

_REF_PATTERN = re.compile(r"\{\{(\w+(?:\.\w+)*)\}\}")

# Condition operators for safe evaluation (no eval())
_CONDITION_OPS = {
    "==": lambda a, b: str(a) == str(b),
    "!=": lambda a, b: str(a) != str(b),
    ">": lambda a, b: float(a) > float(b),
    "<": lambda a, b: float(a) < float(b),
    ">=": lambda a, b: float(a) >= float(b),
    "<=": lambda a, b: float(a) <= float(b),
}


class ChainExecutor:
    """Executes compiled tool chains via the tool gateway."""

    async def execute(
        self,
        compiled_chain: CompiledChain,
        user_email: Optional[str] = None,
        correlation_id: Optional[str] = None,
    ) -> ChainExecutionResult:
        """Execute a compiled chain.

        Args:
            compiled_chain: The compiled chain to execute.
            user_email: Email of the user executing the chain.
            correlation_id: Optional tracking ID.

        Returns:
            ChainExecutionResult with step results and aggregated output.
        """
        if not correlation_id:
            correlation_id = str(uuid.uuid4())

        execution_id = uuid.uuid4().hex
        start_time = time.time()
        all_step_results: List[StepResult] = []
        context: Dict[str, Any] = {}
        context["_params"] = compiled_chain.parameters
        all_success = True
        chain_error: Optional[str] = None

        # Persist execution record
        self._persist_execution_start(execution_id, compiled_chain, user_email, correlation_id)

        try:
            for layer in compiled_chain.execution_layers:
                if len(layer) == 1:
                    # Sequential: single step per layer
                    step = layer[0]
                    step_result = await self._execute_step(step, context, compiled_chain.parameters)
                    all_step_results.append(step_result)

                    if step_result.success:
                        context[step_result.step_id] = step_result.result
                    elif step.on_error == "fail":
                        all_success = False
                        chain_error = f"Step '{step.step_id}' failed: {step_result.error}"
                        break
                    elif step.on_error == "continue":
                        all_success = False
                        context[step_result.step_id] = step_result.result
                    # on_error == "skip": just continue
                else:
                    # Parallel: multiple steps in layer
                    tasks = [
                        self._execute_step(step, context, compiled_chain.parameters)
                        for step in layer
                    ]
                    layer_results = await asyncio.gather(*tasks, return_exceptions=True)

                    for i, r in enumerate(layer_results):
                        if isinstance(r, Exception):
                            step_result = StepResult(
                                step_id=layer[i].step_id,
                                tool_name=layer[i].tool_name,
                                success=False,
                                error=str(r),
                            )
                        else:
                            step_result = r

                        all_step_results.append(step_result)

                        if step_result.success:
                            context[step_result.step_id] = step_result.result
                        elif layer[i].on_error == "fail":
                            all_success = False
                            chain_error = f"Step '{step_result.step_id}' failed: {step_result.error}"
                        elif layer[i].on_error == "continue":
                            all_success = False

                    if chain_error:
                        break

        except asyncio.TimeoutError:
            all_success = False
            chain_error = f"Chain execution timed out after {settings.tool_chain_max_execution_time}s"
        except Exception as e:
            all_success = False
            chain_error = f"Chain execution error: {e}"

        total_time = (time.time() - start_time) * 1000

        # Aggregate output from output_mapping
        output = self._aggregate_output(context, compiled_chain.output_mapping)

        result = ChainExecutionResult(
            execution_id=execution_id,
            template_name=compiled_chain.template_name,
            correlation_id=correlation_id,
            success=all_success and not chain_error,
            steps=all_step_results,
            output=output,
            total_execution_time_ms=total_time,
            error=chain_error,
        )

        # Persist completion
        self._persist_execution_complete(execution_id, result)

        return result

    async def _execute_step(
        self,
        step: CompiledStep,
        context: Dict[str, Any],
        parameters: Dict[str, Any],
    ) -> StepResult:
        """Execute a single step with retry and condition logic."""
        # Check condition
        if step.condition:
            if not self._evaluate_condition(step.condition, context, parameters):
                return StepResult(
                    step_id=step.step_id,
                    tool_name=step.tool_name,
                    success=True,
                    skipped=True,
                )

        # Resolve arguments
        resolved_args = self._resolve_arguments(step.arguments_template, context, parameters)

        # Determine retry config
        max_attempts = 1
        backoff = settings.tool_chain_default_backoff_seconds
        multiplier = settings.tool_chain_default_backoff_multiplier
        if step.retry:
            max_attempts = 1 + step.retry.max_attempts
            backoff = step.retry.backoff_seconds
            multiplier = step.retry.backoff_multiplier

        last_error: Optional[str] = None
        retry_count = 0
        start_time = time.time()

        for attempt in range(max_attempts):
            try:
                result = await asyncio.wait_for(
                    self._invoke_tool(step.tool_name, resolved_args),
                    timeout=step.timeout,
                )
                execution_time_ms = (time.time() - start_time) * 1000
                return StepResult(
                    step_id=step.step_id,
                    tool_name=step.tool_name,
                    success=True,
                    result=result,
                    execution_time_ms=execution_time_ms,
                    retry_count=retry_count,
                )
            except asyncio.TimeoutError:
                last_error = f"Timed out after {step.timeout}s"
                retry_count = attempt
            except Exception as e:
                last_error = str(e)
                retry_count = attempt

            # Sleep before retry (except on last attempt)
            if attempt < max_attempts - 1:
                sleep_time = backoff * (multiplier ** attempt)
                await asyncio.sleep(sleep_time)

        execution_time_ms = (time.time() - start_time) * 1000
        return StepResult(
            step_id=step.step_id,
            tool_name=step.tool_name,
            success=False,
            error=last_error,
            execution_time_ms=execution_time_ms,
            retry_count=retry_count,
        )

    async def _invoke_tool(self, tool_name: str, arguments: Dict[str, Any]) -> Any:
        """Invoke a tool through the tool gateway."""
        from mcpgateway.db import get_db  # pylint: disable=import-outside-toplevel
        from mcpgateway.services.tool_service import tool_service  # pylint: disable=import-outside-toplevel

        db_gen = get_db()
        db = next(db_gen)
        try:
            result = await tool_service.invoke_tool(
                db=db,
                name=tool_name,
                arguments=arguments,
            )
            # Normalize result to dict
            if hasattr(result, "model_dump"):
                return result.model_dump()
            elif hasattr(result, "__dict__"):
                return result.__dict__
            return result
        finally:
            try:
                next(db_gen)
            except StopIteration:
                pass

    def _resolve_arguments(
        self,
        template: Any,
        context: Dict[str, Any],
        parameters: Dict[str, Any],
    ) -> Any:
        """Recursively resolve {{ref}} patterns in argument templates."""
        if isinstance(template, str):
            # Check if the entire string is a single reference
            match = _REF_PATTERN.fullmatch(template.strip())
            if match:
                ref = match.group(1)
                resolved = self._resolve_reference(ref, context, parameters)
                if resolved is not None:
                    return resolved
                return template

            # Otherwise, substitute all references within the string
            def replacer(m: re.Match) -> str:
                ref = m.group(1)
                resolved = self._resolve_reference(ref, context, parameters)
                return str(resolved) if resolved is not None else m.group(0)

            return _REF_PATTERN.sub(replacer, template)

        elif isinstance(template, dict):
            return {k: self._resolve_arguments(v, context, parameters) for k, v in template.items()}
        elif isinstance(template, list):
            return [self._resolve_arguments(item, context, parameters) for item in template]
        return template

    def _resolve_reference(
        self,
        ref: str,
        context: Dict[str, Any],
        parameters: Dict[str, Any],
    ) -> Any:
        """Resolve a single reference like 'param_name' or 'step_id.field'."""
        if "." in ref:
            parts = ref.split(".", 1)
            step_id, field = parts[0], parts[1]
            step_result = context.get(step_id)
            if step_result is None:
                return None
            if isinstance(step_result, dict):
                # Support nested dot access
                current = step_result
                for part in field.split("."):
                    if isinstance(current, dict) and part in current:
                        current = current[part]
                    else:
                        return None
                return current
            return getattr(step_result, field, None)
        else:
            # Parameter reference
            return parameters.get(ref)

    def _evaluate_condition(
        self,
        condition: str,
        context: Dict[str, Any],
        parameters: Dict[str, Any],
    ) -> bool:
        """Safely evaluate a condition expression."""
        # First resolve any {{refs}} in the condition string
        resolved = self._resolve_arguments(condition, context, parameters)
        if not isinstance(resolved, str):
            return bool(resolved)

        # Parse "left op right" pattern
        for op_str, op_func in _CONDITION_OPS.items():
            if op_str in resolved:
                parts = resolved.split(op_str, 1)
                if len(parts) == 2:
                    left = parts[0].strip()
                    right = parts[1].strip()
                    try:
                        return op_func(left, right)
                    except (ValueError, TypeError):
                        return False

        # If no operator found, treat as truthy check
        return resolved.lower() not in ("false", "0", "", "none", "null")

    def _aggregate_output(
        self,
        context: Dict[str, Any],
        output_mapping: List[ToolChainOutputMapping],
    ) -> Dict[str, Any]:
        """Map step outputs to final chain output."""
        output: Dict[str, Any] = {}
        for mapping in output_mapping:
            if "." in mapping.source:
                parts = mapping.source.split(".", 1)
                step_id, field = parts[0], parts[1]
                step_result = context.get(step_id)
                if isinstance(step_result, dict):
                    current = step_result
                    for part in field.split("."):
                        if isinstance(current, dict) and part in current:
                            current = current[part]
                        else:
                            current = None
                            break
                    output[mapping.key] = current
                else:
                    output[mapping.key] = None
            else:
                output[mapping.key] = context.get(mapping.source)
        return output

    def _persist_execution_start(
        self,
        execution_id: str,
        compiled_chain: CompiledChain,
        user_email: Optional[str],
        correlation_id: str,
    ) -> None:
        """Persist chain execution start to the database."""
        try:
            from mcpgateway.db import ChainExecution, fresh_db_session  # pylint: disable=import-outside-toplevel

            with fresh_db_session() as db:
                # Look up template ID by name
                from mcpgateway.db import ToolChainTemplate  # pylint: disable=import-outside-toplevel

                template_row = db.query(ToolChainTemplate).filter(
                    ToolChainTemplate.name == compiled_chain.template_name
                ).first()

                execution = ChainExecution(
                    id=execution_id,
                    template_id=template_row.id if template_row else "unknown",
                    correlation_id=correlation_id,
                    parameter_values=compiled_chain.parameters,
                    status="running",
                    executed_by=user_email,
                )
                db.add(execution)
                db.commit()
        except Exception as e:
            logger.warning(f"Failed to persist execution start: {e}")

    def _persist_execution_complete(
        self,
        execution_id: str,
        result: ChainExecutionResult,
    ) -> None:
        """Persist chain execution completion to the database."""
        try:
            from mcpgateway.db import (  # pylint: disable=import-outside-toplevel
                ChainExecution,
                ChainStepExecution,
                fresh_db_session,
            )

            with fresh_db_session() as db:
                execution = db.query(ChainExecution).filter(ChainExecution.id == execution_id).first()
                if execution:
                    execution.status = "completed" if result.success else "failed"
                    execution.success = result.success
                    execution.output = result.output
                    execution.error_message = result.error
                    execution.total_execution_time_ms = result.total_execution_time_ms
                    execution.completed_at = datetime.now(timezone.utc)

                    # Persist step executions
                    for step in result.steps:
                        step_exec = ChainStepExecution(
                            execution_id=execution_id,
                            step_id=step.step_id,
                            tool_name=step.tool_name,
                            success=step.success,
                            result=step.result if isinstance(step.result, dict) else None,
                            error_message=step.error,
                            execution_time_ms=step.execution_time_ms,
                            retry_count=step.retry_count,
                            skipped=step.skipped,
                        )
                        db.add(step_exec)

                    db.commit()
        except Exception as e:
            logger.warning(f"Failed to persist execution result: {e}")
