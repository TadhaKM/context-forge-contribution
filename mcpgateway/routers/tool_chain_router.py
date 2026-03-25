# -*- coding: utf-8 -*-
"""REST API router for tool chain templates and workflow automation.

Copyright 2025
SPDX-License-Identifier: Apache-2.0
"""

import logging
import uuid
from typing import Any, Dict, List, Optional

from fastapi import APIRouter, Depends, HTTPException, Path, Query, status
from pydantic import BaseModel, Field
from sqlalchemy.orm import Session

from mcpgateway.db import get_db
from mcpgateway.middleware.rbac import get_current_user_with_permissions

logger = logging.getLogger(__name__)

router = APIRouter(prefix="/api/v1/tool-chains", tags=["Tool Chains"])


# ===================================
# Request / Response Models
# ===================================


class CreateTemplateRequest(BaseModel):
    """Request body for creating a template."""

    name: str = Field(..., min_length=1, max_length=255)
    version: str = Field(default="1.0.0", max_length=50)
    description: Optional[str] = None
    category: Optional[str] = None
    tags: List[str] = Field(default_factory=list)
    template: Dict[str, Any] = Field(..., description="Full template definition")


class UpdateTemplateRequest(BaseModel):
    """Request body for updating a template."""

    description: Optional[str] = None
    category: Optional[str] = None
    tags: Optional[List[str]] = None
    enabled: Optional[bool] = None


class ExecuteTemplateRequest(BaseModel):
    """Request body for executing a template."""

    parameter_values: Dict[str, Any] = Field(default_factory=dict)
    correlation_id: Optional[str] = None


class ForkTemplateRequest(BaseModel):
    """Request body for forking a template."""

    new_name: str = Field(..., min_length=1, max_length=255)


class PublishTemplateRequest(BaseModel):
    """Request body for publishing a template."""

    visibility: str = Field(default="organization", description="private, organization, or public")


class TemplateResponse(BaseModel):
    """Template details response."""

    id: str
    name: str
    version: str
    description: Optional[str] = None
    author: Optional[str] = None
    category: Optional[str] = None
    tags: List[str] = Field(default_factory=list)
    visibility: str = "private"
    is_builtin: bool = False
    forked_from: Optional[str] = None
    usage_count: int = 0
    quality_score: Optional[float] = None
    enabled: bool = True
    template_json: Optional[Dict[str, Any]] = None
    created_at: Optional[str] = None
    updated_at: Optional[str] = None


class TemplateListResponse(BaseModel):
    """Response for listing templates."""

    templates: List[TemplateResponse]
    total_count: int
    has_more: bool


class ExecutionResponse(BaseModel):
    """Response for chain execution."""

    execution_id: str
    template_name: str
    correlation_id: str
    success: bool
    steps: List[Dict[str, Any]] = Field(default_factory=list)
    output: Dict[str, Any] = Field(default_factory=dict)
    total_execution_time_ms: float = 0.0
    error: Optional[str] = None


# ===================================
# Endpoints
# ===================================


@router.post("/", response_model=TemplateResponse, status_code=status.HTTP_201_CREATED)
async def create_template(
    req: CreateTemplateRequest,
    current_user_ctx: dict = Depends(get_current_user_with_permissions),
    db: Session = Depends(get_db),
) -> TemplateResponse:
    """Create a new tool chain template."""
    from mcpgateway.tool_chains.registry import get_tool_chain_registry_service  # pylint: disable=import-outside-toplevel
    from mcpgateway.tool_chains.schemas import ToolChainTemplateDef  # pylint: disable=import-outside-toplevel

    user_email = current_user_ctx.get("email")

    try:
        # Parse the template definition
        template_data = req.template.copy()
        template_data["name"] = req.name
        template_data["version"] = req.version
        if req.description:
            template_data["description"] = req.description
        if req.category:
            template_data["category"] = req.category
        if req.tags:
            template_data["tags"] = req.tags

        template_def = ToolChainTemplateDef(**template_data)

        registry = get_tool_chain_registry_service()
        template_id = registry.create_template(db, template_def, author=user_email)
        db.commit()

        result = registry.get_template(db, template_id)
        return TemplateResponse(**result)

    except ValueError as e:
        raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail=str(e)) from e
    except Exception as e:
        logger.error(f"Failed to create template: {e}")
        raise HTTPException(status_code=status.HTTP_500_INTERNAL_SERVER_ERROR, detail=str(e)) from e


@router.get("/", response_model=TemplateListResponse)
async def list_templates(
    category: Optional[str] = Query(None, description="Filter by category"),
    tags: Optional[str] = Query(None, description="Comma-separated tags"),
    author: Optional[str] = Query(None, description="Filter by author"),
    search: Optional[str] = Query(None, description="Search text"),
    limit: int = Query(50, ge=1, le=200, description="Maximum results"),
    offset: int = Query(0, ge=0, description="Number of results to skip"),
    current_user_ctx: dict = Depends(get_current_user_with_permissions),
    db: Session = Depends(get_db),
) -> TemplateListResponse:
    """List tool chain templates with optional filtering."""
    from mcpgateway.tool_chains.registry import get_tool_chain_registry_service  # pylint: disable=import-outside-toplevel

    registry = get_tool_chain_registry_service()
    tag_list = [t.strip() for t in tags.split(",")] if tags else None

    result = registry.list_templates(
        db, category=category, tags=tag_list, author=author, search=search, limit=limit, offset=offset
    )
    return TemplateListResponse(
        templates=[TemplateResponse(**t) for t in result["templates"]],
        total_count=result["total_count"],
        has_more=result["has_more"],
    )


@router.get("/builtin", response_model=TemplateListResponse)
async def list_builtin_templates(
    current_user_ctx: dict = Depends(get_current_user_with_permissions),
    db: Session = Depends(get_db),
) -> TemplateListResponse:
    """List built-in tool chain templates."""
    from mcpgateway.db import ToolChainTemplate  # pylint: disable=import-outside-toplevel
    from mcpgateway.tool_chains.registry import get_tool_chain_registry_service  # pylint: disable=import-outside-toplevel

    registry = get_tool_chain_registry_service()
    rows = db.query(ToolChainTemplate).filter(ToolChainTemplate.is_builtin == True).all()  # noqa: E712
    templates = [TemplateResponse(**registry._row_to_dict(r)) for r in rows]
    return TemplateListResponse(templates=templates, total_count=len(templates), has_more=False)


@router.get("/{template_id}", response_model=TemplateResponse)
async def get_template(
    template_id: str = Path(..., description="Template ID"),
    current_user_ctx: dict = Depends(get_current_user_with_permissions),
    db: Session = Depends(get_db),
) -> TemplateResponse:
    """Get a tool chain template by ID."""
    from mcpgateway.tool_chains.registry import get_tool_chain_registry_service  # pylint: disable=import-outside-toplevel

    registry = get_tool_chain_registry_service()
    result = registry.get_template(db, template_id)
    if not result:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Template not found")
    return TemplateResponse(**result)


@router.put("/{template_id}", response_model=TemplateResponse)
async def update_template(
    req: UpdateTemplateRequest,
    template_id: str = Path(..., description="Template ID"),
    current_user_ctx: dict = Depends(get_current_user_with_permissions),
    db: Session = Depends(get_db),
) -> TemplateResponse:
    """Update a tool chain template."""
    from mcpgateway.tool_chains.registry import get_tool_chain_registry_service  # pylint: disable=import-outside-toplevel

    registry = get_tool_chain_registry_service()
    updates = {k: v for k, v in req.model_dump().items() if v is not None}

    if not registry.update_template(db, template_id, updates):
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Template not found")

    db.commit()
    result = registry.get_template(db, template_id)
    return TemplateResponse(**result)


@router.delete("/{template_id}", status_code=status.HTTP_204_NO_CONTENT)
async def delete_template(
    template_id: str = Path(..., description="Template ID"),
    current_user_ctx: dict = Depends(get_current_user_with_permissions),
    db: Session = Depends(get_db),
) -> None:
    """Delete a tool chain template."""
    from mcpgateway.tool_chains.registry import get_tool_chain_registry_service  # pylint: disable=import-outside-toplevel

    registry = get_tool_chain_registry_service()
    if not registry.delete_template(db, template_id):
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Template not found")
    db.commit()


@router.post("/{template_id}/execute", response_model=ExecutionResponse)
async def execute_template(
    req: ExecuteTemplateRequest,
    template_id: str = Path(..., description="Template ID"),
    current_user_ctx: dict = Depends(get_current_user_with_permissions),
    db: Session = Depends(get_db),
) -> ExecutionResponse:
    """Execute a tool chain template."""
    from mcpgateway.tool_chains.compiler import ChainCompiler  # pylint: disable=import-outside-toplevel
    from mcpgateway.tool_chains.executor import ChainExecutor  # pylint: disable=import-outside-toplevel
    from mcpgateway.tool_chains.registry import get_tool_chain_registry_service  # pylint: disable=import-outside-toplevel
    from mcpgateway.tool_chains.schemas import ToolChainTemplateDef  # pylint: disable=import-outside-toplevel

    user_email = current_user_ctx.get("email")
    registry = get_tool_chain_registry_service()

    template_data = registry.get_template(db, template_id)
    if not template_data:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Template not found")

    try:
        template_def = ToolChainTemplateDef(**template_data["template_json"])
        compiler = ChainCompiler()
        compiled = compiler.compile(template_def, req.parameter_values)

        executor = ChainExecutor()
        result = await executor.execute(compiled, user_email=user_email, correlation_id=req.correlation_id)

        # Increment usage count
        registry.increment_usage_count(db, template_id)
        db.commit()

        return ExecutionResponse(
            execution_id=result.execution_id,
            template_name=result.template_name,
            correlation_id=result.correlation_id,
            success=result.success,
            steps=[s.model_dump() for s in result.steps],
            output=result.output,
            total_execution_time_ms=result.total_execution_time_ms,
            error=result.error,
        )
    except Exception as e:
        logger.error(f"Failed to execute template: {e}")
        raise HTTPException(status_code=status.HTTP_500_INTERNAL_SERVER_ERROR, detail=str(e)) from e


@router.post("/{template_id}/fork", response_model=TemplateResponse, status_code=status.HTTP_201_CREATED)
async def fork_template(
    req: ForkTemplateRequest,
    template_id: str = Path(..., description="Template ID to fork"),
    current_user_ctx: dict = Depends(get_current_user_with_permissions),
    db: Session = Depends(get_db),
) -> TemplateResponse:
    """Fork a tool chain template."""
    from mcpgateway.tool_chains.registry import get_tool_chain_registry_service  # pylint: disable=import-outside-toplevel

    user_email = current_user_ctx.get("email", "anonymous")
    registry = get_tool_chain_registry_service()

    fork_id = registry.fork_template(db, template_id, req.new_name, user_email)
    if not fork_id:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Source template not found")

    db.commit()
    result = registry.get_template(db, fork_id)
    return TemplateResponse(**result)


@router.post("/{template_id}/publish", response_model=TemplateResponse)
async def publish_template(
    req: PublishTemplateRequest,
    template_id: str = Path(..., description="Template ID"),
    current_user_ctx: dict = Depends(get_current_user_with_permissions),
    db: Session = Depends(get_db),
) -> TemplateResponse:
    """Publish a template (set visibility)."""
    from mcpgateway.tool_chains.registry import get_tool_chain_registry_service  # pylint: disable=import-outside-toplevel

    registry = get_tool_chain_registry_service()

    try:
        if not registry.publish_template(db, template_id, req.visibility):
            raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Template not found")
    except ValueError as e:
        raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail=str(e)) from e

    db.commit()
    result = registry.get_template(db, template_id)
    return TemplateResponse(**result)


@router.get("/executions/{execution_id}", response_model=ExecutionResponse)
async def get_execution(
    execution_id: str = Path(..., description="Execution ID"),
    current_user_ctx: dict = Depends(get_current_user_with_permissions),
    db: Session = Depends(get_db),
) -> ExecutionResponse:
    """Get execution details by ID."""
    from mcpgateway.db import ChainExecution, ChainStepExecution  # pylint: disable=import-outside-toplevel

    execution = db.query(ChainExecution).filter(ChainExecution.id == execution_id).first()
    if not execution:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Execution not found")

    steps = db.query(ChainStepExecution).filter(ChainStepExecution.execution_id == execution_id).all()

    return ExecutionResponse(
        execution_id=execution.id,
        template_name=execution.template.name if execution.template else "unknown",
        correlation_id=execution.correlation_id or "",
        success=execution.success or False,
        steps=[
            {
                "step_id": s.step_id,
                "tool_name": s.tool_name,
                "success": s.success,
                "result": s.result,
                "error": s.error_message,
                "execution_time_ms": s.execution_time_ms or 0,
                "retry_count": s.retry_count,
                "skipped": s.skipped,
            }
            for s in steps
        ],
        output=execution.output or {},
        total_execution_time_ms=execution.total_execution_time_ms or 0,
        error=execution.error_message,
    )
