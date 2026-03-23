# -*- coding: utf-8 -*-
"""Unit tests for tool chain template schemas.

Copyright 2025
SPDX-License-Identifier: Apache-2.0
"""

import pytest
from pydantic import ValidationError

from mcpgateway.tool_chains.schemas import (
    ChainExecutionResult,
    CompiledChain,
    CompiledStep,
    ErrorHandlingConfig,
    RetryConfig,
    StepResult,
    ToolChainOutputMapping,
    ToolChainParameterDef,
    ToolChainStepDef,
    ToolChainTemplateDef,
)


class TestRetryConfig:
    def test_defaults(self):
        r = RetryConfig()
        assert r.max_attempts == 2
        assert r.backoff_seconds == 1.0
        assert r.backoff_multiplier == 2.0

    def test_custom_values(self):
        r = RetryConfig(max_attempts=5, backoff_seconds=0.5, backoff_multiplier=3.0)
        assert r.max_attempts == 5

    def test_invalid_max_attempts(self):
        with pytest.raises(ValidationError):
            RetryConfig(max_attempts=20)


class TestToolChainParameterDef:
    def test_minimal(self):
        p = ToolChainParameterDef(name="url")
        assert p.name == "url"
        assert p.type == "string"
        assert p.required is True
        assert p.default is None

    def test_all_fields(self):
        p = ToolChainParameterDef(
            name="format",
            type="string",
            required=False,
            default="json",
            description="Output format",
            enum=["json", "csv", "xml"],
        )
        assert p.enum == ["json", "csv", "xml"]

    def test_invalid_type(self):
        with pytest.raises(ValidationError, match="Invalid type"):
            ToolChainParameterDef(name="x", type="array")

    def test_valid_types(self):
        for t in ["string", "integer", "float", "boolean", "json"]:
            p = ToolChainParameterDef(name="x", type=t)
            assert p.type == t


class TestToolChainStepDef:
    def test_minimal(self):
        s = ToolChainStepDef(step_id="s1", tool_name="my_tool")
        assert s.step_id == "s1"
        assert s.tool_name == "my_tool"
        assert s.arguments == {}
        assert s.depends_on == []
        assert s.on_error == "fail"

    def test_with_arguments_and_deps(self):
        s = ToolChainStepDef(
            step_id="s2",
            tool_name="transform",
            arguments={"data": "{{s1.output}}", "format": "{{fmt}}"},
            depends_on=["s1"],
            timeout=30,
        )
        assert s.depends_on == ["s1"]
        assert s.timeout == 30

    def test_invalid_on_error(self):
        with pytest.raises(ValidationError, match="Invalid on_error"):
            ToolChainStepDef(step_id="s1", tool_name="t", on_error="abort")


class TestToolChainTemplateDef:
    def test_minimal(self):
        t = ToolChainTemplateDef(
            name="test_chain",
            steps=[ToolChainStepDef(step_id="s1", tool_name="tool1")],
        )
        assert t.name == "test_chain"
        assert t.version == "1.0.0"
        assert t.execution_mode == "sequential"

    def test_all_fields(self):
        t = ToolChainTemplateDef(
            name="full_chain",
            version="2.1.0",
            description="A full chain",
            author="test_user",
            category="data",
            tags=["etl", "data"],
            parameters=[ToolChainParameterDef(name="src")],
            steps=[
                ToolChainStepDef(step_id="s1", tool_name="fetch"),
                ToolChainStepDef(step_id="s2", tool_name="store", depends_on=["s1"]),
            ],
            output_mapping=[ToolChainOutputMapping(key="result", source="s2.id")],
            execution_mode="dag",
            error_handling=ErrorHandlingConfig(default_on_error="continue"),
        )
        assert t.execution_mode == "dag"
        assert len(t.output_mapping) == 1

    def test_invalid_execution_mode(self):
        with pytest.raises(ValidationError, match="Invalid execution_mode"):
            ToolChainTemplateDef(
                name="bad",
                steps=[ToolChainStepDef(step_id="s1", tool_name="t")],
                execution_mode="streaming",
            )

    def test_empty_steps_rejected(self):
        with pytest.raises(ValidationError):
            ToolChainTemplateDef(name="bad", steps=[])


class TestStepResult:
    def test_success(self):
        r = StepResult(step_id="s1", tool_name="t", success=True, result={"key": "val"})
        assert r.success is True
        assert r.retry_count == 0
        assert r.skipped is False

    def test_failure(self):
        r = StepResult(step_id="s1", tool_name="t", success=False, error="timeout")
        assert r.error == "timeout"


class TestChainExecutionResult:
    def test_success(self):
        r = ChainExecutionResult(
            execution_id="abc",
            template_name="chain1",
            correlation_id="cor1",
            success=True,
            output={"result": "done"},
            total_execution_time_ms=150.5,
        )
        assert r.success is True
        assert r.total_execution_time_ms == 150.5


class TestCompiledStep:
    def test_defaults(self):
        s = CompiledStep(step_id="s1", tool_name="t")
        assert s.on_error == "fail"
        assert s.arguments_template == {}


class TestCompiledChain:
    def test_defaults(self):
        c = CompiledChain(template_name="test")
        assert c.execution_layers == []
        assert c.parameters == {}
