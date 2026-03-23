# -*- coding: utf-8 -*-
"""Unit tests for the chain executor.

Copyright 2025
SPDX-License-Identifier: Apache-2.0
"""

import asyncio
from unittest.mock import AsyncMock, MagicMock, patch

import pytest

from mcpgateway.tool_chains.executor import ChainExecutor
from mcpgateway.tool_chains.schemas import (
    CompiledChain,
    CompiledStep,
    RetryConfig,
    ToolChainOutputMapping,
)


@pytest.fixture
def executor():
    return ChainExecutor()


def _make_compiled_chain(**kwargs) -> CompiledChain:
    defaults = {
        "template_name": "test_chain",
        "execution_layers": [[CompiledStep(step_id="s1", tool_name="tool1", timeout=30)]],
        "parameters": {},
        "output_mapping": [],
    }
    defaults.update(kwargs)
    return CompiledChain(**defaults)


def _mock_invoke_tool(return_value=None):
    """Create a mock for _invoke_tool that returns a dict directly."""
    return AsyncMock(return_value=return_value or {"content": "ok", "is_error": False})


class TestSingleStepExecution:
    @pytest.mark.asyncio
    async def test_single_step_success(self, executor):
        chain = _make_compiled_chain()
        mock_invoke = _mock_invoke_tool({"content": "result_data"})

        with patch.object(executor, "_invoke_tool", mock_invoke):
            with patch.object(executor, "_persist_execution_start"):
                with patch.object(executor, "_persist_execution_complete"):
                    result = await executor.execute(chain)

        assert result.success is True
        assert len(result.steps) == 1
        assert result.steps[0].success is True
        assert result.steps[0].tool_name == "tool1"
        assert result.total_execution_time_ms > 0

    @pytest.mark.asyncio
    async def test_single_step_failure(self, executor):
        chain = _make_compiled_chain()
        mock_invoke = AsyncMock(side_effect=Exception("tool error"))

        with patch.object(executor, "_invoke_tool", mock_invoke):
            with patch.object(executor, "_persist_execution_start"):
                with patch.object(executor, "_persist_execution_complete"):
                    result = await executor.execute(chain)

        assert result.success is False
        assert result.steps[0].success is False
        assert "tool error" in result.steps[0].error


class TestMultiStepSequentialExecution:
    @pytest.mark.asyncio
    async def test_two_step_sequential(self, executor):
        chain = _make_compiled_chain(
            execution_layers=[
                [CompiledStep(step_id="s1", tool_name="t1", timeout=30)],
                [CompiledStep(step_id="s2", tool_name="t2", timeout=30, arguments_template={"data": "{{s1.content}}"})],
            ],
        )
        # _invoke_tool already returns the normalized dict (model_dump happens inside)
        mock_invoke = AsyncMock(side_effect=[
            {"content": "step1_data"},
            {"content": "step2_data"},
        ])

        with patch.object(executor, "_invoke_tool", mock_invoke):
            with patch.object(executor, "_persist_execution_start"):
                with patch.object(executor, "_persist_execution_complete"):
                    result = await executor.execute(chain)

        assert result.success is True
        assert len(result.steps) == 2
        # Verify second step received resolved argument
        call_args = mock_invoke.call_args_list[1]
        assert call_args[0][1]["data"] == "step1_data"

    @pytest.mark.asyncio
    async def test_sequential_stops_on_fail(self, executor):
        chain = _make_compiled_chain(
            execution_layers=[
                [CompiledStep(step_id="s1", tool_name="t1", timeout=30, on_error="fail")],
                [CompiledStep(step_id="s2", tool_name="t2", timeout=30)],
            ],
        )
        mock_invoke = AsyncMock(side_effect=Exception("fail"))

        with patch.object(executor, "_invoke_tool", mock_invoke):
            with patch.object(executor, "_persist_execution_start"):
                with patch.object(executor, "_persist_execution_complete"):
                    result = await executor.execute(chain)

        assert result.success is False
        assert len(result.steps) == 1  # Second step not executed

    @pytest.mark.asyncio
    async def test_continue_on_error(self, executor):
        chain = _make_compiled_chain(
            execution_layers=[
                [CompiledStep(step_id="s1", tool_name="t1", timeout=30, on_error="continue")],
                [CompiledStep(step_id="s2", tool_name="t2", timeout=30)],
            ],
        )
        mock_invoke = AsyncMock(side_effect=[Exception("fail"), {"ok": True}])

        with patch.object(executor, "_invoke_tool", mock_invoke):
            with patch.object(executor, "_persist_execution_start"):
                with patch.object(executor, "_persist_execution_complete"):
                    result = await executor.execute(chain)

        assert result.success is False  # Overall still false due to step 1 failure
        assert len(result.steps) == 2  # Both steps executed

    @pytest.mark.asyncio
    async def test_skip_on_error(self, executor):
        chain = _make_compiled_chain(
            execution_layers=[
                [CompiledStep(step_id="s1", tool_name="t1", timeout=30, on_error="skip")],
                [CompiledStep(step_id="s2", tool_name="t2", timeout=30)],
            ],
        )
        mock_invoke = AsyncMock(side_effect=[Exception("fail"), {"ok": True}])

        with patch.object(executor, "_invoke_tool", mock_invoke):
            with patch.object(executor, "_persist_execution_start"):
                with patch.object(executor, "_persist_execution_complete"):
                    result = await executor.execute(chain)

        assert len(result.steps) == 2


class TestContextPassing:
    @pytest.mark.asyncio
    async def test_step_output_available_in_context(self, executor):
        chain = _make_compiled_chain(
            execution_layers=[
                [CompiledStep(step_id="fetch", tool_name="t1", timeout=30)],
                [CompiledStep(step_id="transform", tool_name="t2", timeout=30, arguments_template={"input": "{{fetch.data}}"})],
            ],
        )
        mock_invoke = AsyncMock(side_effect=[
            {"data": [1, 2, 3]},
            {"result": "done"},
        ])

        with patch.object(executor, "_invoke_tool", mock_invoke):
            with patch.object(executor, "_persist_execution_start"):
                with patch.object(executor, "_persist_execution_complete"):
                    result = await executor.execute(chain)

        assert result.success is True
        # Check the resolved argument passed to step 2
        call_args = mock_invoke.call_args_list[1]
        assert call_args[0][1]["input"] == [1, 2, 3]


class TestOutputMapping:
    @pytest.mark.asyncio
    async def test_output_mapping_resolves(self, executor):
        chain = _make_compiled_chain(
            execution_layers=[
                [CompiledStep(step_id="s1", tool_name="t1", timeout=30)],
            ],
            output_mapping=[
                ToolChainOutputMapping(key="final_result", source="s1.content"),
            ],
        )
        mock_invoke = _mock_invoke_tool({"content": "hello_world"})

        with patch.object(executor, "_invoke_tool", mock_invoke):
            with patch.object(executor, "_persist_execution_start"):
                with patch.object(executor, "_persist_execution_complete"):
                    result = await executor.execute(chain)

        assert result.output["final_result"] == "hello_world"

    @pytest.mark.asyncio
    async def test_output_mapping_missing_field(self, executor):
        chain = _make_compiled_chain(
            execution_layers=[
                [CompiledStep(step_id="s1", tool_name="t1", timeout=30)],
            ],
            output_mapping=[
                ToolChainOutputMapping(key="missing", source="s1.nonexistent"),
            ],
        )
        mock_invoke = _mock_invoke_tool({"content": "data"})

        with patch.object(executor, "_invoke_tool", mock_invoke):
            with patch.object(executor, "_persist_execution_start"):
                with patch.object(executor, "_persist_execution_complete"):
                    result = await executor.execute(chain)

        assert result.output["missing"] is None


class TestConditionEvaluation:
    @pytest.mark.asyncio
    async def test_condition_true_executes(self, executor):
        chain = _make_compiled_chain(
            parameters={"run_step": "true"},
            execution_layers=[
                [CompiledStep(step_id="s1", tool_name="t1", timeout=30, condition="{{run_step}} == true")],
            ],
        )
        mock_invoke = _mock_invoke_tool({"ok": True})

        with patch.object(executor, "_invoke_tool", mock_invoke):
            with patch.object(executor, "_persist_execution_start"):
                with patch.object(executor, "_persist_execution_complete"):
                    result = await executor.execute(chain)

        assert result.steps[0].success is True
        assert result.steps[0].skipped is False

    @pytest.mark.asyncio
    async def test_condition_false_skips(self, executor):
        chain = _make_compiled_chain(
            parameters={"run_step": "false"},
            execution_layers=[
                [CompiledStep(step_id="s1", tool_name="t1", timeout=30, condition="{{run_step}} == true")],
            ],
        )

        with patch.object(executor, "_invoke_tool", AsyncMock()):
            with patch.object(executor, "_persist_execution_start"):
                with patch.object(executor, "_persist_execution_complete"):
                    result = await executor.execute(chain)

        assert result.steps[0].skipped is True


class TestReferenceResolution:
    def test_resolve_param_reference(self, executor):
        result = executor._resolve_arguments(
            {"url": "{{api_url}}", "count": "{{limit}}"},
            {},
            {"api_url": "https://example.com", "limit": 10},
        )
        assert result["url"] == "https://example.com"
        assert result["count"] == 10

    def test_resolve_step_reference(self, executor):
        context = {"s1": {"data": "hello"}}
        result = executor._resolve_arguments(
            {"input": "{{s1.data}}"},
            context,
            {},
        )
        assert result["input"] == "hello"

    def test_resolve_nested_dict(self, executor):
        result = executor._resolve_arguments(
            {"config": {"url": "{{base_url}}", "retries": 3}},
            {},
            {"base_url": "https://example.com"},
        )
        assert result["config"]["url"] == "https://example.com"
        assert result["config"]["retries"] == 3

    def test_resolve_list(self, executor):
        result = executor._resolve_arguments(
            {"items": ["{{item1}}", "{{item2}}"]},
            {},
            {"item1": "a", "item2": "b"},
        )
        assert result["items"] == ["a", "b"]

    def test_unresolved_reference_kept(self, executor):
        result = executor._resolve_arguments(
            {"url": "{{missing}}"},
            {},
            {},
        )
        assert result["url"] == "{{missing}}"

    def test_string_interpolation(self, executor):
        result = executor._resolve_arguments(
            {"msg": "Hello {{name}}, you have {{count}} items"},
            {},
            {"name": "Alice", "count": 5},
        )
        assert result["msg"] == "Hello Alice, you have 5 items"


class TestCorrelationId:
    @pytest.mark.asyncio
    async def test_provided_correlation_id(self, executor):
        chain = _make_compiled_chain()
        mock_invoke = _mock_invoke_tool()

        with patch.object(executor, "_invoke_tool", mock_invoke):
            with patch.object(executor, "_persist_execution_start"):
                with patch.object(executor, "_persist_execution_complete"):
                    result = await executor.execute(chain, correlation_id="test-123")

        assert result.correlation_id == "test-123"

    @pytest.mark.asyncio
    async def test_auto_generated_correlation_id(self, executor):
        chain = _make_compiled_chain()
        mock_invoke = _mock_invoke_tool()

        with patch.object(executor, "_invoke_tool", mock_invoke):
            with patch.object(executor, "_persist_execution_start"):
                with patch.object(executor, "_persist_execution_complete"):
                    result = await executor.execute(chain)

        assert result.correlation_id is not None
        assert len(result.correlation_id) > 0
