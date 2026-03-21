# -*- coding: utf-8 -*-
"""Location: ./mcpgateway/services/agent_orchestration_service.py
Copyright 2025
SPDX-License-Identifier: Apache-2.0

Agent Orchestration Service for multi-agent workflows.

Supports sequential, parallel, and DAG-based execution of task steps
across multiple A2A agents, with output mapping between steps.
"""

# Standard
import asyncio
import logging
import time
import uuid
from collections import defaultdict, deque
from typing import Any, Dict, List, Optional

# First-Party
from mcpgateway.config import settings
from mcpgateway.db import get_db
from mcpgateway.services.a2a_service import A2AAgentService

logger = logging.getLogger(__name__)


class AgentOrchestrationService:
    """Executes multi-agent workflows with sequential, parallel, or DAG execution."""

    def __init__(self):
        self.a2a_service = A2AAgentService()

    async def execute(
        self,
        steps: List[Dict[str, Any]],
        execution_mode: str = "sequential",
        correlation_id: Optional[str] = None,
    ) -> Dict[str, Any]:
        """Execute an orchestration plan.

        Args:
            steps: List of step dicts, each with at least agent_name, task.
                   Optional: step_id, parameters, timeout, depends_on, output_mapping.
            execution_mode: "sequential", "parallel", or "dag".
            correlation_id: Optional tracking ID.

        Returns:
            Dict with keys: success, steps, aggregated_result.
        """
        if not correlation_id:
            correlation_id = str(uuid.uuid4())

        # Normalize steps — ensure each has a step_id
        for i, step in enumerate(steps):
            if "step_id" not in step:
                step["step_id"] = f"step-{i}"

        if execution_mode == "sequential":
            return await self._execute_sequential(steps, correlation_id)
        elif execution_mode == "parallel":
            return await self._execute_parallel(steps, correlation_id)
        elif execution_mode == "dag":
            return await self._execute_dag(steps, correlation_id)
        else:
            return {
                "success": False,
                "steps": [],
                "aggregated_result": {"error": f"Unknown execution_mode: {execution_mode}"},
            }

    async def _execute_step(
        self,
        step: Dict[str, Any],
        context: Dict[str, Any],
    ) -> Dict[str, Any]:
        """Execute a single step.

        Args:
            step: Step definition dict.
            context: Accumulated outputs from previous steps for output_mapping.

        Returns:
            Step result dict with step_id, agent_name, success, result, error, execution_time_ms.
        """
        step_id = step.get("step_id", "unknown")
        agent_name = step.get("agent_name", "")
        task = step.get("task", "")
        parameters = dict(step.get("parameters", {}))
        timeout = step.get("timeout") or settings.a2a_delegation_timeout

        # Apply output_mapping: substitute {{step_id.field}} references
        output_mapping = step.get("output_mapping", {})
        for param_key, mapping_ref in output_mapping.items():
            if isinstance(mapping_ref, str) and "." in mapping_ref:
                ref_step, ref_field = mapping_ref.split(".", 1)
                prev_result = context.get(ref_step)
                if prev_result and isinstance(prev_result, dict):
                    parameters[param_key] = prev_result.get(ref_field)

        start_time = time.time()
        try:
            db_gen = get_db()
            db = next(db_gen)
            try:
                invoke_params = {**parameters, "task": task}
                result = await asyncio.wait_for(
                    self.a2a_service.invoke_agent(
                        db=db,
                        agent_name=agent_name,
                        parameters=invoke_params,
                    ),
                    timeout=timeout,
                )
                execution_time_ms = (time.time() - start_time) * 1000
                return {
                    "step_id": step_id,
                    "agent_name": agent_name,
                    "success": True,
                    "result": result,
                    "error": None,
                    "execution_time_ms": execution_time_ms,
                }
            finally:
                try:
                    next(db_gen)
                except StopIteration:
                    pass
        except asyncio.TimeoutError:
            execution_time_ms = (time.time() - start_time) * 1000
            return {
                "step_id": step_id,
                "agent_name": agent_name,
                "success": False,
                "result": None,
                "error": f"Timed out after {timeout}s",
                "execution_time_ms": execution_time_ms,
            }
        except Exception as e:
            execution_time_ms = (time.time() - start_time) * 1000
            return {
                "step_id": step_id,
                "agent_name": agent_name,
                "success": False,
                "result": None,
                "error": str(e),
                "execution_time_ms": execution_time_ms,
            }

    async def _execute_sequential(
        self, steps: List[Dict[str, Any]], correlation_id: str
    ) -> Dict[str, Any]:
        """Execute steps one after another, passing context forward."""
        results = []
        context: Dict[str, Any] = {}
        all_success = True

        for step in steps[: settings.a2a_orchestration_max_steps]:
            step_result = await self._execute_step(step, context)
            results.append(step_result)

            if step_result["success"]:
                context[step_result["step_id"]] = step_result["result"]
            else:
                all_success = False
                break  # Stop on first failure in sequential mode

        return {
            "success": all_success,
            "steps": results,
            "aggregated_result": self._aggregate_results(results),
        }

    async def _execute_parallel(
        self, steps: List[Dict[str, Any]], correlation_id: str
    ) -> Dict[str, Any]:
        """Execute all steps concurrently."""
        capped_steps = steps[: settings.a2a_orchestration_max_steps]
        context: Dict[str, Any] = {}  # No cross-step context in parallel

        tasks = [self._execute_step(step, context) for step in capped_steps]
        results = await asyncio.gather(*tasks, return_exceptions=True)

        step_results = []
        for r in results:
            if isinstance(r, Exception):
                step_results.append({
                    "step_id": "unknown",
                    "agent_name": "unknown",
                    "success": False,
                    "result": None,
                    "error": str(r),
                    "execution_time_ms": 0,
                })
            else:
                step_results.append(r)

        all_success = all(r["success"] for r in step_results)

        return {
            "success": all_success,
            "steps": step_results,
            "aggregated_result": self._aggregate_results(step_results),
        }

    async def _execute_dag(
        self, steps: List[Dict[str, Any]], correlation_id: str
    ) -> Dict[str, Any]:
        """Execute steps respecting depends_on ordering (topological sort)."""
        step_map = {s["step_id"]: s for s in steps[: settings.a2a_orchestration_max_steps]}

        # Build adjacency for topological sort
        in_degree: Dict[str, int] = defaultdict(int)
        dependents: Dict[str, List[str]] = defaultdict(list)

        for sid in step_map:
            in_degree.setdefault(sid, 0)

        for sid, step in step_map.items():
            deps = step.get("depends_on", [])
            for dep in deps:
                if dep in step_map:
                    dependents[dep].append(sid)
                    in_degree[sid] += 1

        # BFS layers
        queue = deque([sid for sid, deg in in_degree.items() if deg == 0])
        results = []
        context: Dict[str, Any] = {}
        all_success = True

        while queue:
            # Execute current layer in parallel
            current_layer = list(queue)
            queue.clear()

            layer_steps = [step_map[sid] for sid in current_layer]
            if settings.a2a_orchestration_parallel_execution:
                tasks = [self._execute_step(s, context) for s in layer_steps]
                layer_results = await asyncio.gather(*tasks, return_exceptions=True)
            else:
                layer_results = []
                for s in layer_steps:
                    layer_results.append(await self._execute_step(s, context))

            for r in layer_results:
                if isinstance(r, Exception):
                    step_result = {
                        "step_id": "unknown",
                        "agent_name": "unknown",
                        "success": False,
                        "result": None,
                        "error": str(r),
                        "execution_time_ms": 0,
                    }
                else:
                    step_result = r

                results.append(step_result)

                if step_result["success"]:
                    context[step_result["step_id"]] = step_result["result"]
                    # Unblock dependents
                    for dep in dependents.get(step_result["step_id"], []):
                        in_degree[dep] -= 1
                        if in_degree[dep] == 0:
                            queue.append(dep)
                else:
                    all_success = False

        return {
            "success": all_success,
            "steps": results,
            "aggregated_result": self._aggregate_results(results),
        }

    def _aggregate_results(self, step_results: List[Dict[str, Any]]) -> Dict[str, Any]:
        """Combine step results into an aggregate."""
        successful = [r for r in step_results if r.get("success")]
        failed = [r for r in step_results if not r.get("success")]

        return {
            "total_steps": len(step_results),
            "successful_steps": len(successful),
            "failed_steps": len(failed),
            "step_outputs": {
                r["step_id"]: r["result"] for r in successful
            },
        }
