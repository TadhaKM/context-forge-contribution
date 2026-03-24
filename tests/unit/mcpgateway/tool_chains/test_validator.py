# -*- coding: utf-8 -*-
"""Unit tests for tool chain template validator.

Copyright 2025
SPDX-License-Identifier: Apache-2.0
"""

import pytest

from mcpgateway.tool_chains.schemas import (
    ToolChainOutputMapping,
    ToolChainParameterDef,
    ToolChainStepDef,
    ToolChainTemplateDef,
)
from mcpgateway.tool_chains.validator import ToolChainValidator


@pytest.fixture
def validator():
    return ToolChainValidator()


def _make_template(**kwargs) -> ToolChainTemplateDef:
    """Helper to create a template with defaults."""
    defaults = {
        "name": "test",
        "version": "1.0.0",
        "steps": [ToolChainStepDef(step_id="s1", tool_name="tool1")],
    }
    defaults.update(kwargs)
    return ToolChainTemplateDef(**defaults)


class TestVersionFormat:
    def test_valid_version(self, validator):
        t = _make_template(version="1.0.0")
        errors = validator.validate(t)
        assert not errors

    def test_valid_version_multi_digit(self, validator):
        t = _make_template(version="12.34.56")
        errors = validator.validate(t)
        assert not errors

    def test_invalid_version_missing_patch(self, validator):
        t = _make_template(version="1.0")
        errors = validator.validate(t)
        assert any("version" in e.lower() for e in errors)

    def test_invalid_version_alpha(self, validator):
        t = _make_template(version="v1.0.0")
        errors = validator.validate(t)
        assert any("version" in e.lower() for e in errors)


class TestStepIdUniqueness:
    def test_unique_ids(self, validator):
        t = _make_template(steps=[
            ToolChainStepDef(step_id="s1", tool_name="t1"),
            ToolChainStepDef(step_id="s2", tool_name="t2"),
        ])
        errors = validator.validate(t)
        assert not errors

    def test_duplicate_ids(self, validator):
        t = _make_template(steps=[
            ToolChainStepDef(step_id="s1", tool_name="t1"),
            ToolChainStepDef(step_id="s1", tool_name="t2"),
        ])
        errors = validator.validate(t)
        assert any("Duplicate step_id 's1'" in e for e in errors)


class TestCycleDetection:
    def test_no_cycle(self, validator):
        t = _make_template(
            execution_mode="dag",
            steps=[
                ToolChainStepDef(step_id="a", tool_name="t"),
                ToolChainStepDef(step_id="b", tool_name="t", depends_on=["a"]),
                ToolChainStepDef(step_id="c", tool_name="t", depends_on=["b"]),
            ],
        )
        errors = validator.validate(t)
        assert not errors

    def test_simple_cycle(self, validator):
        t = _make_template(
            execution_mode="dag",
            steps=[
                ToolChainStepDef(step_id="a", tool_name="t", depends_on=["b"]),
                ToolChainStepDef(step_id="b", tool_name="t", depends_on=["a"]),
            ],
        )
        errors = validator.validate(t)
        assert any("Circular dependency" in e for e in errors)

    def test_triangle_cycle(self, validator):
        t = _make_template(
            execution_mode="dag",
            steps=[
                ToolChainStepDef(step_id="a", tool_name="t", depends_on=["c"]),
                ToolChainStepDef(step_id="b", tool_name="t", depends_on=["a"]),
                ToolChainStepDef(step_id="c", tool_name="t", depends_on=["b"]),
            ],
        )
        errors = validator.validate(t)
        assert any("Circular dependency" in e for e in errors)

    def test_self_dependency(self, validator):
        t = _make_template(
            execution_mode="dag",
            steps=[
                ToolChainStepDef(step_id="a", tool_name="t", depends_on=["a"]),
            ],
        )
        errors = validator.validate(t)
        assert any("depends on itself" in e for e in errors)


class TestParameterReferences:
    def test_valid_param_reference(self, validator):
        t = _make_template(
            parameters=[ToolChainParameterDef(name="url")],
            steps=[
                ToolChainStepDef(step_id="s1", tool_name="t", arguments={"target": "{{url}}"}),
            ],
        )
        errors = validator.validate(t)
        assert not errors

    def test_undefined_param_reference(self, validator):
        t = _make_template(
            parameters=[],
            steps=[
                ToolChainStepDef(step_id="s1", tool_name="t", arguments={"target": "{{missing_param}}"}),
            ],
        )
        errors = validator.validate(t)
        assert any("undefined parameter" in e.lower() for e in errors)

    def test_nested_param_reference(self, validator):
        t = _make_template(
            parameters=[ToolChainParameterDef(name="url")],
            steps=[
                ToolChainStepDef(
                    step_id="s1",
                    tool_name="t",
                    arguments={"config": {"target": "{{url}}", "retries": 3}},
                ),
            ],
        )
        errors = validator.validate(t)
        assert not errors


class TestStepReferences:
    def test_valid_step_reference(self, validator):
        t = _make_template(
            steps=[
                ToolChainStepDef(step_id="s1", tool_name="t1"),
                ToolChainStepDef(step_id="s2", tool_name="t2", arguments={"data": "{{s1.output}}"}),
            ],
        )
        errors = validator.validate(t)
        assert not errors

    def test_undefined_step_reference(self, validator):
        t = _make_template(
            steps=[
                ToolChainStepDef(step_id="s1", tool_name="t1", arguments={"data": "{{nonexistent.output}}"}),
            ],
        )
        errors = validator.validate(t)
        assert any("undefined step" in e.lower() for e in errors)

    def test_forward_reference_in_sequential(self, validator):
        t = _make_template(
            execution_mode="sequential",
            steps=[
                ToolChainStepDef(step_id="s1", tool_name="t1", arguments={"data": "{{s2.output}}"}),
                ToolChainStepDef(step_id="s2", tool_name="t2"),
            ],
        )
        errors = validator.validate(t)
        assert any("does not execute before it" in e for e in errors)


class TestOutputMapping:
    def test_valid_mapping(self, validator):
        t = _make_template(
            steps=[ToolChainStepDef(step_id="s1", tool_name="t")],
            output_mapping=[ToolChainOutputMapping(key="result", source="s1.output")],
        )
        errors = validator.validate(t)
        assert not errors

    def test_undefined_step_in_mapping(self, validator):
        t = _make_template(
            steps=[ToolChainStepDef(step_id="s1", tool_name="t")],
            output_mapping=[ToolChainOutputMapping(key="result", source="missing.output")],
        )
        errors = validator.validate(t)
        assert any("undefined step" in e.lower() for e in errors)

    def test_invalid_mapping_format(self, validator):
        t = _make_template(
            steps=[ToolChainStepDef(step_id="s1", tool_name="t")],
            output_mapping=[ToolChainOutputMapping(key="result", source="no_dot")],
        )
        errors = validator.validate(t)
        assert any("step_id.field" in e for e in errors)


class TestDependsOnValidity:
    def test_valid_deps(self, validator):
        t = _make_template(
            execution_mode="dag",
            steps=[
                ToolChainStepDef(step_id="a", tool_name="t"),
                ToolChainStepDef(step_id="b", tool_name="t", depends_on=["a"]),
            ],
        )
        errors = validator.validate(t)
        assert not errors

    def test_undefined_dep(self, validator):
        t = _make_template(
            execution_mode="dag",
            steps=[
                ToolChainStepDef(step_id="a", tool_name="t", depends_on=["nonexistent"]),
            ],
        )
        errors = validator.validate(t)
        assert any("undefined step 'nonexistent'" in e for e in errors)


class TestFullValidation:
    def test_complex_valid_template(self, validator):
        t = ToolChainTemplateDef(
            name="data_pipeline",
            version="2.0.0",
            description="ETL pipeline",
            author="test",
            category="data",
            tags=["etl"],
            parameters=[
                ToolChainParameterDef(name="source_url", type="string"),
                ToolChainParameterDef(name="format", type="string", required=False, default="json"),
            ],
            steps=[
                ToolChainStepDef(step_id="fetch", tool_name="http_get", arguments={"url": "{{source_url}}"}),
                ToolChainStepDef(step_id="transform", tool_name="data_transform", arguments={"data": "{{fetch.content}}", "format": "{{format}}"}, depends_on=["fetch"]),
                ToolChainStepDef(step_id="store", tool_name="data_store", arguments={"data": "{{transform.result}}"}, depends_on=["transform"]),
            ],
            output_mapping=[
                ToolChainOutputMapping(key="stored_id", source="store.record_id"),
            ],
            execution_mode="dag",
        )
        errors = validator.validate(t)
        assert not errors
