# -*- coding: utf-8 -*-
"""Pydantic schemas for tool chain templates and workflow automation.

Copyright 2025
SPDX-License-Identifier: Apache-2.0
"""

from typing import Any, Dict, List, Optional

from pydantic import BaseModel, Field, field_validator


class RetryConfig(BaseModel):
    """Retry configuration for a chain step."""

    max_attempts: int = Field(default=2, ge=0, le=10, description="Maximum retry attempts")
    backoff_seconds: float = Field(default=1.0, ge=0.1, le=60.0, description="Initial backoff in seconds")
    backoff_multiplier: float = Field(default=2.0, ge=1.0, le=10.0, description="Backoff multiplier")


class ToolChainParameterDef(BaseModel):
    """Definition of a template parameter."""

    name: str = Field(..., min_length=1, max_length=100, description="Parameter name")
    type: str = Field(default="string", description="Parameter type: string, integer, float, boolean, json")
    required: bool = Field(default=True, description="Whether the parameter is required")
    default: Optional[Any] = Field(default=None, description="Default value if not provided")
    description: Optional[str] = Field(default=None, description="Human-readable description")
    enum: Optional[List[Any]] = Field(default=None, description="Allowed values")

    @field_validator("type")
    @classmethod
    def validate_type(cls, v: str) -> str:
        allowed = {"string", "integer", "float", "boolean", "json"}
        if v not in allowed:
            raise ValueError(f"Invalid type '{v}'. Must be one of: {allowed}")
        return v


class ToolChainStepDef(BaseModel):
    """Definition of a single step in a tool chain."""

    step_id: str = Field(..., min_length=1, max_length=100, description="Unique step identifier")
    name: Optional[str] = Field(default=None, description="Human-readable step name")
    tool_name: str = Field(..., min_length=1, description="Tool to invoke")
    arguments: Dict[str, Any] = Field(default_factory=dict, description="Arguments with {{param}} and {{step.field}} references")
    depends_on: List[str] = Field(default_factory=list, description="Step IDs this step depends on")
    condition: Optional[str] = Field(default=None, description="Condition expression (e.g. '{{step.success}} == true')")
    timeout: Optional[int] = Field(default=None, ge=1, le=3600, description="Per-step timeout in seconds")
    retry: Optional[RetryConfig] = Field(default=None, description="Retry configuration")
    on_error: str = Field(default="fail", description="Error policy: fail, skip, or continue")

    @field_validator("on_error")
    @classmethod
    def validate_on_error(cls, v: str) -> str:
        allowed = {"fail", "skip", "continue"}
        if v not in allowed:
            raise ValueError(f"Invalid on_error '{v}'. Must be one of: {allowed}")
        return v


class ToolChainOutputMapping(BaseModel):
    """Maps a step output to the final chain output."""

    key: str = Field(..., min_length=1, description="Output key name")
    source: str = Field(..., min_length=1, description="Source reference (e.g. 'step_id.field')")


class ErrorHandlingConfig(BaseModel):
    """Global error handling configuration for the chain."""

    default_on_error: str = Field(default="fail", description="Default error policy for steps")
    default_retry: Optional[RetryConfig] = Field(default=None, description="Default retry config for steps")


class ToolChainTemplateDef(BaseModel):
    """Full tool chain template definition (parsed from YAML)."""

    name: str = Field(..., min_length=1, max_length=255, description="Template name")
    version: str = Field(default="1.0.0", max_length=50, description="Semantic version")
    description: Optional[str] = Field(default=None, description="Template description")
    author: Optional[str] = Field(default=None, max_length=255, description="Template author")
    category: Optional[str] = Field(default=None, max_length=100, description="Template category")
    tags: List[str] = Field(default_factory=list, description="Template tags")
    parameters: List[ToolChainParameterDef] = Field(default_factory=list, description="Template parameters")
    steps: List[ToolChainStepDef] = Field(..., min_length=1, description="Workflow steps")
    output_mapping: List[ToolChainOutputMapping] = Field(default_factory=list, description="Output mappings")
    execution_mode: str = Field(default="sequential", description="Execution mode: sequential, parallel, dag")
    error_handling: Optional[ErrorHandlingConfig] = Field(default=None, description="Global error handling config")

    @field_validator("execution_mode")
    @classmethod
    def validate_execution_mode(cls, v: str) -> str:
        allowed = {"sequential", "parallel", "dag"}
        if v not in allowed:
            raise ValueError(f"Invalid execution_mode '{v}'. Must be one of: {allowed}")
        return v


class StepResult(BaseModel):
    """Result of executing a single chain step."""

    step_id: str
    tool_name: str
    success: bool
    result: Optional[Any] = None
    error: Optional[str] = None
    execution_time_ms: float = 0.0
    retry_count: int = 0
    skipped: bool = False


class ChainExecutionResult(BaseModel):
    """Result of executing a complete tool chain."""

    execution_id: str
    template_name: str
    correlation_id: str
    success: bool
    steps: List[StepResult] = Field(default_factory=list)
    output: Dict[str, Any] = Field(default_factory=dict)
    total_execution_time_ms: float = 0.0
    error: Optional[str] = None


class CompiledStep(BaseModel):
    """A step ready for execution after compilation."""

    step_id: str
    tool_name: str
    arguments_template: Dict[str, Any] = Field(default_factory=dict)
    depends_on: List[str] = Field(default_factory=list)
    condition: Optional[str] = None
    timeout: Optional[int] = None
    retry: Optional[RetryConfig] = None
    on_error: str = "fail"


class CompiledChain(BaseModel):
    """A compiled chain ready for execution."""

    template_name: str
    execution_layers: List[List[CompiledStep]] = Field(default_factory=list)
    parameters: Dict[str, Any] = Field(default_factory=dict)
    output_mapping: List[ToolChainOutputMapping] = Field(default_factory=list)
    error_handling: Optional[ErrorHandlingConfig] = None
