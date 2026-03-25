# -*- coding: utf-8 -*-
"""Unit tests for the chain compiler.

Copyright 2025
SPDX-License-Identifier: Apache-2.0
"""

import pytest
from unittest.mock import patch

from mcpgateway.tool_chains.compiler import ChainCompiler, CompilationError
from mcpgateway.tool_chains.schemas import (
    ErrorHandlingConfig,
    RetryConfig,
    ToolChainOutputMapping,
    ToolChainParameterDef,
    ToolChainStepDef,
    ToolChainTemplateDef,
)


@pytest.fixture
def compiler():
    return ChainCompiler()


def _make_template(**kwargs) -> ToolChainTemplateDef:
    defaults = {
        "name": "test",
        "version": "1.0.0",
        "steps": [ToolChainStepDef(step_id="s1", tool_name="tool1")],
    }
    defaults.update(kwargs)
    return ToolChainTemplateDef(**defaults)


class TestSequentialCompilation:
    def test_single_step(self, compiler):
        t = _make_template()
        result = compiler.compile(t, {})
        assert len(result.execution_layers) == 1
        assert len(result.execution_layers[0]) == 1
        assert result.execution_layers[0][0].step_id == "s1"

    def test_multi_step_sequential(self, compiler):
        t = _make_template(steps=[
            ToolChainStepDef(step_id="s1", tool_name="t1"),
            ToolChainStepDef(step_id="s2", tool_name="t2"),
            ToolChainStepDef(step_id="s3", tool_name="t3"),
        ])
        result = compiler.compile(t, {})
        assert len(result.execution_layers) == 3
        for layer in result.execution_layers:
            assert len(layer) == 1

    def test_template_name_preserved(self, compiler):
        t = _make_template(name="my_chain")
        result = compiler.compile(t, {})
        assert result.template_name == "my_chain"


class TestParameterResolution:
    def test_required_param_provided(self, compiler):
        t = _make_template(
            parameters=[ToolChainParameterDef(name="url", type="string")],
            steps=[ToolChainStepDef(step_id="s1", tool_name="t", arguments={"target": "{{url}}"})],
        )
        result = compiler.compile(t, {"url": "https://example.com"})
        assert result.parameters["url"] == "https://example.com"

    def test_required_param_missing(self, compiler):
        t = _make_template(
            parameters=[ToolChainParameterDef(name="url", type="string")],
            steps=[ToolChainStepDef(step_id="s1", tool_name="t")],
        )
        with pytest.raises(CompilationError, match="Required parameter 'url' not provided"):
            compiler.compile(t, {})

    def test_optional_param_uses_default(self, compiler):
        t = _make_template(
            parameters=[ToolChainParameterDef(name="fmt", type="string", required=False, default="json")],
            steps=[ToolChainStepDef(step_id="s1", tool_name="t")],
        )
        result = compiler.compile(t, {})
        assert result.parameters["fmt"] == "json"

    def test_integer_type_coercion(self, compiler):
        t = _make_template(
            parameters=[ToolChainParameterDef(name="count", type="integer")],
            steps=[ToolChainStepDef(step_id="s1", tool_name="t")],
        )
        result = compiler.compile(t, {"count": "5"})
        assert result.parameters["count"] == 5

    def test_float_type_coercion(self, compiler):
        t = _make_template(
            parameters=[ToolChainParameterDef(name="rate", type="float")],
            steps=[ToolChainStepDef(step_id="s1", tool_name="t")],
        )
        result = compiler.compile(t, {"rate": "3.14"})
        assert result.parameters["rate"] == 3.14

    def test_boolean_type_coercion(self, compiler):
        t = _make_template(
            parameters=[ToolChainParameterDef(name="flag", type="boolean")],
            steps=[ToolChainStepDef(step_id="s1", tool_name="t")],
        )
        result = compiler.compile(t, {"flag": "true"})
        assert result.parameters["flag"] is True

    def test_enum_valid(self, compiler):
        t = _make_template(
            parameters=[ToolChainParameterDef(name="fmt", type="string", enum=["json", "csv"])],
            steps=[ToolChainStepDef(step_id="s1", tool_name="t")],
        )
        result = compiler.compile(t, {"fmt": "json"})
        assert result.parameters["fmt"] == "json"

    def test_enum_invalid(self, compiler):
        t = _make_template(
            parameters=[ToolChainParameterDef(name="fmt", type="string", enum=["json", "csv"])],
            steps=[ToolChainStepDef(step_id="s1", tool_name="t")],
        )
        with pytest.raises(CompilationError, match="not in allowed values"):
            compiler.compile(t, {"fmt": "xml"})


class TestDAGCompilation:
    def test_independent_steps_one_layer(self, compiler):
        t = _make_template(
            execution_mode="dag",
            steps=[
                ToolChainStepDef(step_id="a", tool_name="t"),
                ToolChainStepDef(step_id="b", tool_name="t"),
            ],
        )
        result = compiler.compile(t, {})
        assert len(result.execution_layers) == 1
        assert len(result.execution_layers[0]) == 2

    def test_linear_dependency_chain(self, compiler):
        t = _make_template(
            execution_mode="dag",
            steps=[
                ToolChainStepDef(step_id="a", tool_name="t"),
                ToolChainStepDef(step_id="b", tool_name="t", depends_on=["a"]),
                ToolChainStepDef(step_id="c", tool_name="t", depends_on=["b"]),
            ],
        )
        result = compiler.compile(t, {})
        assert len(result.execution_layers) == 3

    def test_diamond_dag(self, compiler):
        t = _make_template(
            execution_mode="dag",
            steps=[
                ToolChainStepDef(step_id="root", tool_name="t"),
                ToolChainStepDef(step_id="left", tool_name="t", depends_on=["root"]),
                ToolChainStepDef(step_id="right", tool_name="t", depends_on=["root"]),
                ToolChainStepDef(step_id="join", tool_name="t", depends_on=["left", "right"]),
            ],
        )
        result = compiler.compile(t, {})
        # Layer 0: root, Layer 1: left+right, Layer 2: join
        assert len(result.execution_layers) == 3
        assert len(result.execution_layers[0]) == 1
        assert len(result.execution_layers[1]) == 2
        assert len(result.execution_layers[2]) == 1

    def test_cycle_rejected(self, compiler):
        t = _make_template(
            execution_mode="dag",
            steps=[
                ToolChainStepDef(step_id="a", tool_name="t", depends_on=["b"]),
                ToolChainStepDef(step_id="b", tool_name="t", depends_on=["a"]),
            ],
        )
        with pytest.raises(CompilationError, match="validation failed"):
            compiler.compile(t, {})


class TestParallelCompilation:
    def test_all_steps_one_layer(self, compiler):
        t = _make_template(
            execution_mode="parallel",
            steps=[
                ToolChainStepDef(step_id="a", tool_name="t"),
                ToolChainStepDef(step_id="b", tool_name="t"),
                ToolChainStepDef(step_id="c", tool_name="t"),
            ],
        )
        result = compiler.compile(t, {})
        assert len(result.execution_layers) == 1
        assert len(result.execution_layers[0]) == 3


class TestStepLimitEnforcement:
    def test_exceeds_max_steps(self, compiler):
        steps = [ToolChainStepDef(step_id=f"s{i}", tool_name="t") for i in range(25)]
        t = _make_template(steps=steps)
        with patch("mcpgateway.tool_chains.compiler.settings") as mock_settings:
            mock_settings.tool_chain_max_steps = 20
            mock_settings.tool_chain_default_timeout = 60
            with pytest.raises(CompilationError, match="exceeding limit"):
                compiler.compile(t, {})


class TestErrorHandlingConfig:
    def test_default_on_error_propagated(self, compiler):
        t = _make_template(
            error_handling=ErrorHandlingConfig(default_on_error="continue"),
            steps=[ToolChainStepDef(step_id="s1", tool_name="t")],
        )
        result = compiler.compile(t, {})
        assert result.execution_layers[0][0].on_error == "continue"

    def test_step_on_error_overrides_default(self, compiler):
        t = _make_template(
            error_handling=ErrorHandlingConfig(default_on_error="continue"),
            steps=[ToolChainStepDef(step_id="s1", tool_name="t", on_error="skip")],
        )
        result = compiler.compile(t, {})
        assert result.execution_layers[0][0].on_error == "skip"

    def test_default_retry_propagated(self, compiler):
        t = _make_template(
            error_handling=ErrorHandlingConfig(
                default_retry=RetryConfig(max_attempts=3, backoff_seconds=2.0)
            ),
            steps=[ToolChainStepDef(step_id="s1", tool_name="t")],
        )
        result = compiler.compile(t, {})
        assert result.execution_layers[0][0].retry.max_attempts == 3


class TestOutputMappingPreserved:
    def test_output_mapping_in_compiled_chain(self, compiler):
        t = _make_template(
            steps=[ToolChainStepDef(step_id="s1", tool_name="t")],
            output_mapping=[ToolChainOutputMapping(key="result", source="s1.output")],
        )
        result = compiler.compile(t, {})
        assert len(result.output_mapping) == 1
        assert result.output_mapping[0].key == "result"
