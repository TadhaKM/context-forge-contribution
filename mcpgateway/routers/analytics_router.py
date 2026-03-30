# -*- coding: utf-8 -*-
"""Location: ./mcpgateway/routers/analytics_router.py
Copyright 2025
SPDX-License-Identifier: Apache-2.0

Analytics and Collaborative Filtering Router.
This module provides FastAPI routes for usage analytics, user preferences,
and collaborative filtering recommendations.

Examples:
    >>> from fastapi import FastAPI
    >>> from mcpgateway.routers.analytics_router import router
    >>> app = FastAPI()
    >>> app.include_router(router, prefix="/api/v1", tags=["Analytics"])
"""

# Standard
from datetime import datetime
from typing import Any, Dict, List, Optional

# Third-Party
from fastapi import APIRouter, Depends, HTTPException, Path, Query, status
from pydantic import BaseModel, Field

# First-Party
from mcpgateway.config import settings
from mcpgateway.middleware.rbac import get_current_user_with_permissions
from mcpgateway.services.collaborative_recommender import collaborative_recommender
from mcpgateway.services.logging_service import LoggingService
from mcpgateway.services.usage_analytics_service import ErrorType, usage_analytics_service
from mcpgateway.services.user_similarity_service import user_similarity_service

# Initialize logging
logging_service = LoggingService()
logger = logging_service.get_logger(__name__)

# Create router
router = APIRouter(prefix="/api/v1", tags=["Analytics"])


# ===================================
# Pydantic Models
# ===================================


class ToolUsageEventRequest(BaseModel):
    """Request model for recording a tool usage event."""

    tool_id: str = Field(..., description="Tool identifier")
    execution_duration_ms: Optional[int] = Field(None, description="Execution time in milliseconds")
    success: bool = Field(True, description="Whether execution succeeded")
    error_message: Optional[str] = Field(None, description="Error message if execution failed")
    error_type: Optional[ErrorType] = Field(None, description="Structured error category (timeout, network, validation, etc.)")
    session_id: Optional[str] = Field(None, description="Session identifier")
    interaction_type: str = Field("invoke", description="Type of interaction: invoke, view, or dismiss")
    context_hash: Optional[str] = Field(None, description="Hashed context for privacy-preserving analytics")
    input_size_bytes: Optional[int] = Field(None, description="Size of tool input payload in bytes", ge=0)
    output_size_bytes: Optional[int] = Field(None, description="Size of tool output payload in bytes", ge=0)


class UserPreferenceRequest(BaseModel):
    """Request model for updating user analytics preferences."""

    analytics_opted_in: bool = Field(..., description="Whether user is opted into analytics")
    data_retention_days: Optional[int] = Field(None, ge=30, le=730, description="Custom retention period in days")


class UserPreferenceResponse(BaseModel):
    """Response model for user preferences."""

    user_email: str
    analytics_opted_in: bool
    data_retention_days: int
    last_updated: datetime


class ToolRecommendation(BaseModel):
    """Single tool recommendation."""

    tool_id: str
    score: float
    reasoning: Optional[Dict[str, Any]] = None


class RecommendationsResponse(BaseModel):
    """Response model for tool recommendations."""

    user_email: str
    recommendations: List[ToolRecommendation]
    algorithm: str
    total_count: int


class SimilarUser(BaseModel):
    """Similar user information."""

    user_email: str
    similarity_score: float


class SimilarUsersResponse(BaseModel):
    """Response model for similar users."""

    user_email: str
    similar_users: List[SimilarUser]
    algorithm: str
    total_count: int


class RecommendationStatsResponse(BaseModel):
    """Response model for recommendation system stats."""

    user_email: str
    user_tool_count: int
    similar_users_count: int
    available_recommendations: int
    cf_enabled: bool
    cf_boost_weight: float
    similarity_algorithm: str


class TrendingTool(BaseModel):
    """Trending tool information."""

    tool_id: str
    usage_count: int
    trend_score: float


class TrendingToolsResponse(BaseModel):
    """Response model for trending tools."""

    trending_tools: List[TrendingTool]
    time_window_days: int
    total_count: int


# ===================================
# Endpoints
# ===================================


@router.post("/analytics/tool-usage", status_code=status.HTTP_201_CREATED)
async def record_tool_usage(
    event: ToolUsageEventRequest,
    current_user_ctx: dict = Depends(get_current_user_with_permissions),
) -> Dict[str, str]:
    """Record a tool usage event for analytics.

    Args:
        event: Tool usage event data
        current_user_ctx: Current user context with permissions

    Returns:
        Success message

    Raises:
        HTTPException: If analytics is disabled or recording fails
    """
    if not settings.analytics_enabled:
        raise HTTPException(status_code=status.HTTP_403_FORBIDDEN, detail="Analytics is disabled")

    user_email = current_user_ctx.get("email")
    user_role = current_user_ctx.get("role")
    user_teams = current_user_ctx.get("teams", [])
    user_team_id = user_teams[0] if user_teams else None

    try:
        await usage_analytics_service.record_usage_event(
            user_email=user_email,
            tool_id=event.tool_id,
            execution_duration_ms=event.execution_duration_ms,
            success=event.success,
            error_message=event.error_message,
            error_type=event.error_type,
            session_id=event.session_id,
            user_role=user_role,
            user_team_id=user_team_id,
            interaction_type=event.interaction_type,
            context_hash=event.context_hash,
            input_size_bytes=event.input_size_bytes,
            output_size_bytes=event.output_size_bytes,
        )
        return {"status": "success", "message": "Tool usage event recorded"}
    except Exception as e:
        logger.error(f"Failed to record tool usage: {e}", exc_info=True)
        raise HTTPException(status_code=status.HTTP_500_INTERNAL_SERVER_ERROR, detail="Failed to record usage event")


@router.get("/users/me/preferences", response_model=UserPreferenceResponse)
async def get_user_preferences(
    current_user_ctx: dict = Depends(get_current_user_with_permissions),
) -> UserPreferenceResponse:
    """Get current user's analytics preferences.

    Args:
        current_user_ctx: Current user context with permissions

    Returns:
        User preferences

    Raises:
        HTTPException: If retrieval fails
    """
    user_email = current_user_ctx.get("email")

    try:
        # Export data includes preferences
        data = await usage_analytics_service.export_user_data(user_email)
        prefs = data["preferences"]

        return UserPreferenceResponse(
            user_email=user_email,
            analytics_opted_in=prefs["analytics_opted_in"],
            data_retention_days=prefs["data_retention_days"],
            last_updated=prefs["last_updated"] if prefs["last_updated"] else datetime.utcnow(),
        )
    except Exception as e:
        logger.error(f"Failed to get user preferences for {user_email}: {e}", exc_info=True)
        raise HTTPException(status_code=status.HTTP_500_INTERNAL_SERVER_ERROR, detail="Failed to retrieve preferences")


@router.put("/users/me/preferences", response_model=UserPreferenceResponse)
async def update_user_preferences(
    preferences: UserPreferenceRequest,
    current_user_ctx: dict = Depends(get_current_user_with_permissions),
) -> UserPreferenceResponse:
    """Update current user's analytics preferences.

    Args:
        preferences: New preference values
        current_user_ctx: Current user context with permissions

    Returns:
        Updated preferences

    Raises:
        HTTPException: If update fails
    """
    if not settings.analytics_allow_opt_out:
        raise HTTPException(status_code=status.HTTP_403_FORBIDDEN, detail="Opt-out is disabled by administrator")

    user_email = current_user_ctx.get("email")

    try:
        await usage_analytics_service.set_user_preference(
            user_email=user_email,
            analytics_opted_in=preferences.analytics_opted_in,
            data_retention_days=preferences.data_retention_days,
        )

        # Return updated preferences
        return await get_user_preferences(current_user_ctx)
    except Exception as e:
        logger.error(f"Failed to update user preferences for {user_email}: {e}", exc_info=True)
        raise HTTPException(status_code=status.HTTP_500_INTERNAL_SERVER_ERROR, detail="Failed to update preferences")


@router.get("/users/me/usage-data")
async def export_user_data(
    current_user_ctx: dict = Depends(get_current_user_with_permissions),
) -> Dict[str, Any]:
    """Export all analytics data for the current user (GDPR/privacy compliance).

    Args:
        current_user_ctx: Current user context with permissions

    Returns:
        All user analytics data

    Raises:
        HTTPException: If export fails or is disabled
    """
    if not settings.analytics_export_enabled:
        raise HTTPException(status_code=status.HTTP_403_FORBIDDEN, detail="Data export is disabled by administrator")

    user_email = current_user_ctx.get("email")

    try:
        data = await usage_analytics_service.export_user_data(user_email)
        return data
    except Exception as e:
        logger.error(f"Failed to export user data for {user_email}: {e}", exc_info=True)
        raise HTTPException(status_code=status.HTTP_500_INTERNAL_SERVER_ERROR, detail="Failed to export data")


@router.delete("/users/me/usage-data", status_code=status.HTTP_200_OK)
async def delete_user_data(
    current_user_ctx: dict = Depends(get_current_user_with_permissions),
) -> Dict[str, Any]:
    """Delete all analytics data for the current user (GDPR right to erasure).

    Args:
        current_user_ctx: Current user context with permissions

    Returns:
        Deletion confirmation with count

    Raises:
        HTTPException: If deletion fails or is disabled
    """
    if not settings.analytics_delete_enabled:
        raise HTTPException(status_code=status.HTTP_403_FORBIDDEN, detail="Data deletion is disabled by administrator")

    user_email = current_user_ctx.get("email")

    try:
        deleted_count = await usage_analytics_service.delete_user_data(user_email)
        return {
            "status": "success",
            "message": f"Deleted {deleted_count} usage events and preferences for {user_email}",
            "deleted_count": deleted_count,
        }
    except Exception as e:
        logger.error(f"Failed to delete user data for {user_email}: {e}", exc_info=True)
        raise HTTPException(status_code=status.HTTP_500_INTERNAL_SERVER_ERROR, detail="Failed to delete data")


@router.get("/users/{target_email}/usage-data")
async def export_user_data_admin(
    target_email: str = Path(..., description="Email address of the user whose data to export"),
    current_user_ctx: dict = Depends(get_current_user_with_permissions),
) -> Dict[str, Any]:
    """Export analytics data for any user by email (admin only, GDPR compliance).

    Satisfies the GDPR right-of-access requirement for administrators acting on
    behalf of a data-subject. The calling account must have the ``platform_admin``
    role; all other roles receive HTTP 403.

    Args:
        target_email: Email of the user whose data to retrieve
        current_user_ctx: Current admin user context with permissions

    Returns:
        All analytics data for the target user

    Raises:
        HTTPException 403: If the caller is not a platform_admin
        HTTPException 403: If data export is disabled by configuration
        HTTPException 500: If the export fails
    """
    if not settings.analytics_export_enabled:
        raise HTTPException(status_code=status.HTTP_403_FORBIDDEN, detail="Data export is disabled by administrator")

    caller_role = current_user_ctx.get("role", "")
    if caller_role != "platform_admin":
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail="Only platform_admin accounts may export another user's analytics data",
        )

    try:
        data = await usage_analytics_service.export_user_data(target_email)
        return data
    except Exception as e:
        logger.error(f"Admin failed to export data for {target_email}: {e}", exc_info=True)
        raise HTTPException(status_code=status.HTTP_500_INTERNAL_SERVER_ERROR, detail="Failed to export data")


@router.get("/recommendations/tools", response_model=RecommendationsResponse)
async def get_tool_recommendations(
    limit: int = Query(10, ge=1, le=50, description="Maximum recommendations to return"),
    include_reasoning: bool = Query(False, description="Include explanation of why tools were recommended"),
    current_user_ctx: dict = Depends(get_current_user_with_permissions),
) -> RecommendationsResponse:
    """Get collaborative filtering tool recommendations for the current user.

    Args:
        limit: Maximum number of recommendations
        include_reasoning: Include reasoning for each recommendation
        current_user_ctx: Current user context with permissions

    Returns:
        Tool recommendations

    Raises:
        HTTPException: If recommendations fail or are disabled
    """
    if not settings.collaborative_filtering_enabled:
        raise HTTPException(status_code=status.HTTP_403_FORBIDDEN, detail="Collaborative filtering is disabled")

    user_email = current_user_ctx.get("email")
    user_teams = current_user_ctx.get("teams", [])
    user_team_id = user_teams[0] if user_teams else None
    user_role = current_user_ctx.get("role")

    try:
        recommendations = await collaborative_recommender.recommend_tools(
            user_email=user_email,
            limit=limit,
            include_reasoning=include_reasoning,
            user_team_id=user_team_id,
            user_role=user_role,
        )

        return RecommendationsResponse(
            user_email=user_email,
            recommendations=[ToolRecommendation(**rec) for rec in recommendations],
            algorithm=settings.cf_similarity_algorithm,
            total_count=len(recommendations),
        )
    except Exception as e:
        logger.error(f"Failed to get recommendations for {user_email}: {e}", exc_info=True)
        raise HTTPException(status_code=status.HTTP_500_INTERNAL_SERVER_ERROR, detail="Failed to generate recommendations")


@router.get("/recommendations/stats", response_model=RecommendationStatsResponse)
async def get_recommendation_stats(
    current_user_ctx: dict = Depends(get_current_user_with_permissions),
) -> RecommendationStatsResponse:
    """Get recommendation system statistics for the current user.

    Args:
        current_user_ctx: Current user context with permissions

    Returns:
        Recommendation system stats

    Raises:
        HTTPException: If stats retrieval fails
    """
    user_email = current_user_ctx.get("email")

    try:
        stats = await collaborative_recommender.get_recommendation_stats(user_email)
        return RecommendationStatsResponse(**stats)
    except Exception as e:
        logger.error(f"Failed to get recommendation stats for {user_email}: {e}", exc_info=True)
        raise HTTPException(status_code=status.HTTP_500_INTERNAL_SERVER_ERROR, detail="Failed to retrieve stats")


@router.get("/users/similar", response_model=SimilarUsersResponse)
async def get_similar_users(
    limit: int = Query(10, ge=1, le=50, description="Maximum similar users to return"),
    current_user_ctx: dict = Depends(get_current_user_with_permissions),
) -> SimilarUsersResponse:
    """Get users most similar to the current user based on tool usage patterns.

    Args:
        limit: Maximum number of similar users
        current_user_ctx: Current user context with permissions

    Returns:
        List of similar users with similarity scores

    Raises:
        HTTPException: If similarity computation fails
    """
    if not settings.collaborative_filtering_enabled:
        raise HTTPException(status_code=status.HTTP_403_FORBIDDEN, detail="Collaborative filtering is disabled")

    user_email = current_user_ctx.get("email")

    try:
        similar_users = await user_similarity_service.get_similar_users(
            user_email=user_email,
            limit=limit,
            algorithm=settings.cf_similarity_algorithm,
        )

        return SimilarUsersResponse(
            user_email=user_email,
            similar_users=[SimilarUser(user_email=email, similarity_score=score) for email, score in similar_users],
            algorithm=settings.cf_similarity_algorithm,
            total_count=len(similar_users),
        )
    except Exception as e:
        logger.error(f"Failed to get similar users for {user_email}: {e}", exc_info=True)
        raise HTTPException(status_code=status.HTTP_500_INTERNAL_SERVER_ERROR, detail="Failed to compute similar users")


@router.get("/tools/trending", response_model=TrendingToolsResponse)
async def get_trending_tools(
    limit: int = Query(10, ge=1, le=50, description="Maximum trending tools to return"),
    time_window_days: int = Query(7, ge=1, le=90, description="Time window for trend analysis in days"),
    team_filter: bool = Query(False, description="Filter by user's team"),
    current_user_ctx: dict = Depends(get_current_user_with_permissions),
) -> TrendingToolsResponse:
    """Get trending tools based on recent usage spikes.

    Args:
        limit: Maximum number of trending tools
        time_window_days: Time window for trend analysis
        team_filter: Whether to filter by user's team
        current_user_ctx: Current user context with permissions

    Returns:
        List of trending tools

    Raises:
        HTTPException: If trending computation fails
    """
    user_teams = current_user_ctx.get("teams", [])
    user_team_id = user_teams[0] if team_filter and user_teams else None

    try:
        trending = await collaborative_recommender.get_trending_tools(
            limit=limit,
            time_window_days=time_window_days,
            user_team_id=user_team_id,
        )

        return TrendingToolsResponse(
            trending_tools=[TrendingTool(**tool) for tool in trending],
            time_window_days=time_window_days,
            total_count=len(trending),
        )
    except Exception as e:
        logger.error(f"Failed to get trending tools: {e}", exc_info=True)
        raise HTTPException(status_code=status.HTTP_500_INTERNAL_SERVER_ERROR, detail="Failed to get trending tools")


# ===================================
# Tool Metrics & Ranking Endpoints
# ===================================


class ToolMetricsResponse(BaseModel):
    """Response model for tool metrics over a time period.

    Example:
        >>> resp = ToolMetricsResponse(tool_id="abc", period="7d", total_invocations=150,
        ...     unique_users=12, unique_sessions=30, success_rate=0.95, error_count=8,
        ...     p50_latency_ms=45.0, p95_latency_ms=120.5, p99_latency_ms=250.0,
        ...     repeat_rate=0.42)
    """

    tool_id: str = Field(..., description="Tool identifier")
    period: str = Field(..., description="Time period (24h, 7d, 30d)")
    total_invocations: int = Field(0, description="Total invocations in the period")
    unique_users: int = Field(0, description="Distinct users who invoked the tool")
    unique_sessions: int = Field(0, description="Distinct sessions")
    success_rate: float = Field(0.0, description="Fraction of successful invocations (0-1)")
    error_count: int = Field(0, description="Number of failed invocations")
    p50_latency_ms: Optional[float] = Field(None, description="Median latency in milliseconds")
    p95_latency_ms: Optional[float] = Field(None, description="95th percentile latency in ms")
    p99_latency_ms: Optional[float] = Field(None, description="99th percentile latency in ms")
    repeat_rate: float = Field(0.0, description="Fraction of users who used the tool more than once")


class ComponentScore(BaseModel):
    """Breakdown of a single ranking component."""

    score: float = Field(..., description="Raw component score (0-1)")
    weight: float = Field(..., description="Weight applied to this component")
    weighted: float = Field(..., description="Weighted contribution (score * weight)")


class ToolRankingResponse(BaseModel):
    """Response model for tool ranking breakdown.

    Example:
        >>> resp = ToolRankingResponse(tool_id="abc", composite_score=0.78,
        ...     global_rank=3, category_rank=1, category="data",
        ...     component_scores={"popularity": ComponentScore(score=0.9, weight=0.25, weighted=0.225)},
        ...     computed_at="2026-03-20T12:00:00Z")
    """

    tool_id: str = Field(..., description="Tool identifier")
    composite_score: float = Field(..., description="Overall composite ranking score (0-1)")
    global_rank: int = Field(..., description="Position among all ranked tools")
    category_rank: Optional[int] = Field(None, description="Position within tool category")
    category: Optional[str] = Field(None, description="Tool category")
    component_scores: Dict[str, ComponentScore] = Field(..., description="Per-component score breakdown")
    computed_at: Optional[str] = Field(None, description="ISO timestamp of last score computation")


class TopTool(BaseModel):
    """A tool entry in the top-tools list."""

    tool_id: str
    tool_name: str
    invocation_count: int


class TrendingToolEntry(BaseModel):
    """A tool entry in the trending-tools list."""

    tool_id: str
    tool_name: str
    trending_score: float
    growth_percentage: float


class SystemOverviewResponse(BaseModel):
    """Response model for system-wide analytics overview.

    Example:
        >>> resp = SystemOverviewResponse(period="7d", total_invocations=5000,
        ...     total_errors=50, overall_success_rate=0.99,
        ...     active_tools_count=42, avg_p50_latency_ms=30.0,
        ...     avg_p95_latency_ms=95.0, top_tools=[], trending_tools=[])
    """

    period: str = Field(..., description="Time period (24h, 7d, 30d)")
    total_invocations: int = Field(0, description="Total invocations across all tools")
    total_errors: int = Field(0, description="Total error count")
    overall_success_rate: float = Field(0.0, description="System-wide success rate (0-1)")
    active_tools_count: int = Field(0, description="Tools with invocations in the period")
    avg_p50_latency_ms: Optional[float] = Field(None, description="Average median latency (ms)")
    avg_p95_latency_ms: Optional[float] = Field(None, description="Average 95th percentile latency (ms)")
    top_tools: List[TopTool] = Field(default_factory=list, description="Top 10 tools by invocation count")
    trending_tools: List[TrendingToolEntry] = Field(default_factory=list, description="Top 10 trending tools")


@router.get(
    "/analytics/tools/{tool_id}/metrics",
    response_model=ToolMetricsResponse,
    summary="Get tool metrics",
    description="Return aggregated metrics for a tool over the specified period. "
    "Includes invocation counts, latency percentiles, success rate, unique users/sessions, and repeat rate.",
)
async def get_tool_metrics(
    tool_id: str = Path(..., description="Tool UUID"),
    period: str = Query("7d", pattern="^(24h|7d|30d)$", description="Time period: 24h, 7d, or 30d"),
) -> ToolMetricsResponse:
    """Return aggregated metrics for a specific tool.

    Args:
        tool_id: The tool's UUID.
        period: Time window (24h, 7d, 30d).

    Returns:
        ToolMetricsResponse with invocation stats and latency percentiles.

    Raises:
        HTTPException 500: If query fails.

    Example:
        GET /api/v1/analytics/tools/abc123/metrics?period=7d
    """
    from mcpgateway.services.analytics_query_service import get_analytics_query_service

    try:
        svc = get_analytics_query_service()
        data = svc.get_tool_metrics(tool_id, period)
        return ToolMetricsResponse(**data)
    except Exception as e:
        logger.error(f"Failed to get tool metrics for {tool_id}: {e}", exc_info=True)
        raise HTTPException(status_code=status.HTTP_500_INTERNAL_SERVER_ERROR, detail="Failed to retrieve tool metrics")


@router.get(
    "/analytics/tools/{tool_id}/ranking",
    response_model=ToolRankingResponse,
    summary="Get tool ranking breakdown",
    description="Return the composite ranking score and per-component breakdown for a tool, "
    "including global and category rank positions.",
)
async def get_tool_ranking(
    tool_id: str = Path(..., description="Tool UUID"),
) -> ToolRankingResponse:
    """Return ranking breakdown for a specific tool.

    Args:
        tool_id: The tool's UUID.

    Returns:
        ToolRankingResponse with scores, ranks, and component breakdown.

    Raises:
        HTTPException 404: If no ranking exists for the tool.
        HTTPException 500: If query fails.

    Example:
        GET /api/v1/analytics/tools/abc123/ranking
    """
    from mcpgateway.services.analytics_query_service import get_analytics_query_service

    try:
        svc = get_analytics_query_service()
        data = svc.get_tool_ranking(tool_id)
        if data is None:
            raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail=f"No ranking data found for tool {tool_id}")
        # Convert nested dicts to ComponentScore models
        component_scores = {k: ComponentScore(**v) for k, v in data["component_scores"].items()}
        return ToolRankingResponse(
            tool_id=data["tool_id"],
            composite_score=data["composite_score"],
            global_rank=data["global_rank"],
            category_rank=data.get("category_rank"),
            category=data.get("category"),
            component_scores=component_scores,
            computed_at=data.get("computed_at"),
        )
    except HTTPException:
        raise
    except Exception as e:
        logger.error(f"Failed to get tool ranking for {tool_id}: {e}", exc_info=True)
        raise HTTPException(status_code=status.HTTP_500_INTERNAL_SERVER_ERROR, detail="Failed to retrieve tool ranking")


@router.get(
    "/analytics/system/overview",
    response_model=SystemOverviewResponse,
    summary="Get system analytics overview",
    description="Return system-wide analytics overview including total invocations, error counts, "
    "success rate, active tool count, latency averages, top tools, and trending tools.",
)
async def get_system_overview(
    period: str = Query("7d", pattern="^(24h|7d|30d)$", description="Time period: 24h, 7d, or 30d"),
) -> SystemOverviewResponse:
    """Return system-wide analytics overview.

    Args:
        period: Time window (24h, 7d, 30d).

    Returns:
        SystemOverviewResponse with aggregated system metrics.

    Raises:
        HTTPException 500: If query fails.

    Example:
        GET /api/v1/analytics/system/overview?period=7d
    """
    from mcpgateway.services.analytics_query_service import get_analytics_query_service

    try:
        svc = get_analytics_query_service()
        data = svc.get_system_overview(period)
        return SystemOverviewResponse(
            period=data["period"],
            total_invocations=data["total_invocations"],
            total_errors=data["total_errors"],
            overall_success_rate=data["overall_success_rate"],
            active_tools_count=data["active_tools_count"],
            avg_p50_latency_ms=data.get("avg_p50_latency_ms"),
            avg_p95_latency_ms=data.get("avg_p95_latency_ms"),
            top_tools=[TopTool(**t) for t in data.get("top_tools", [])],
            trending_tools=[TrendingToolEntry(**t) for t in data.get("trending_tools", [])],
        )
    except Exception as e:
        logger.error(f"Failed to get system overview: {e}", exc_info=True)
        raise HTTPException(status_code=status.HTTP_500_INTERNAL_SERVER_ERROR, detail="Failed to retrieve system overview")


# ===================================
# Anomaly Detection & Declining Tools
# ===================================


class AnomalyEntry(BaseModel):
    """A single anomaly entry."""

    type: str = Field(..., description="Anomaly type (usage_drop, error_spike, latency_spike)")
    severity: str = Field(..., description="Severity (low, medium, high, critical)")
    description: str = Field(..., description="Human-readable description")
    detected_at: str = Field(..., description="ISO timestamp of detection")
    resolved: bool = Field(False, description="Whether the anomaly has been resolved")


class DecliningToolEntry(BaseModel):
    """A tool with detected anomalies."""

    tool_id: str
    tool_name: Optional[str] = None
    anomalies: List[AnomalyEntry] = Field(default_factory=list)


class DecliningToolsResponse(BaseModel):
    """Response for declining tools endpoint."""

    tools: List[DecliningToolEntry] = Field(default_factory=list)
    total_count: int = 0


@router.get(
    "/analytics/tools/declining",
    response_model=DecliningToolsResponse,
    summary="Get declining tools",
    description="List tools with recent anomalies (usage drops, error spikes, latency degradation).",
)
async def get_declining_tools(
    limit: int = Query(20, ge=1, le=100, description="Maximum results"),
    severity: Optional[str] = Query(None, description="Filter by severity (low/medium/high/critical)"),
    current_user_ctx: dict = Depends(get_current_user_with_permissions),
) -> DecliningToolsResponse:
    """List tools with recent anomalies, ordered by severity then recency."""
    from mcpgateway.db import Tool, UsageAnomaly, fresh_db_session  # pylint: disable=import-outside-toplevel

    try:
        with fresh_db_session() as db:
            from datetime import timedelta, timezone as tz  # pylint: disable=import-outside-toplevel
            from sqlalchemy import case as sql_case  # pylint: disable=import-outside-toplevel

            cutoff = datetime.now(tz.utc) - timedelta(hours=48)
            query = db.query(UsageAnomaly).filter(UsageAnomaly.detected_at >= cutoff)

            if severity:
                query = query.filter(UsageAnomaly.severity == severity)

            # Order: critical first, then by detection time
            severity_order = sql_case(
                (UsageAnomaly.severity == "critical", 0),
                (UsageAnomaly.severity == "high", 1),
                (UsageAnomaly.severity == "medium", 2),
                else_=3,
            )
            anomalies = query.order_by(severity_order, UsageAnomaly.detected_at.desc()).all()

            # Group by tool
            from collections import defaultdict  # pylint: disable=import-outside-toplevel

            tool_anomalies: Dict[str, List] = defaultdict(list)
            for a in anomalies:
                tool_anomalies[a.tool_id].append(a)

            # Fetch tool names
            tool_ids = list(tool_anomalies.keys())[:limit]
            tools = {t.id: t.name for t in db.query(Tool).filter(Tool.id.in_(tool_ids)).all()} if tool_ids else {}

            entries = []
            for tid in tool_ids:
                entries.append(DecliningToolEntry(
                    tool_id=tid,
                    tool_name=tools.get(tid),
                    anomalies=[
                        AnomalyEntry(
                            type=a.anomaly_type,
                            severity=a.severity,
                            description=a.description,
                            detected_at=a.detected_at.isoformat(),
                            resolved=a.resolved_at is not None,
                        )
                        for a in tool_anomalies[tid]
                    ],
                ))

            return DecliningToolsResponse(tools=entries, total_count=len(entries))

    except Exception as e:
        logger.error(f"Failed to get declining tools: {e}", exc_info=True)
        raise HTTPException(status_code=status.HTTP_500_INTERNAL_SERVER_ERROR, detail="Failed to retrieve declining tools")


# ===================================
# Owner Dashboard
# ===================================


class DashboardResponse(BaseModel):
    """Complete dashboard data for a tool."""

    tool_id: str
    period: str
    generated_at: str
    overview: Dict[str, Any] = Field(default_factory=dict)
    usage_timeline: List[Dict[str, Any]] = Field(default_factory=list)
    error_timeline: List[Dict[str, Any]] = Field(default_factory=list)
    latency_histogram: Dict[str, int] = Field(default_factory=dict)
    top_users: List[Dict[str, Any]] = Field(default_factory=list)
    retention: Dict[str, float] = Field(default_factory=dict)
    category_benchmarks: Optional[Dict[str, Any]] = None
    quality_signals: Dict[str, Any] = Field(default_factory=dict)
    anomalies: List[Dict[str, Any]] = Field(default_factory=list)
    suggestions: List[Dict[str, Any]] = Field(default_factory=list)


@router.get(
    "/analytics/tools/{tool_id}/dashboard",
    response_model=DashboardResponse,
    summary="Get tool owner dashboard",
    description="Comprehensive dashboard with metrics, timelines, histogram, top users, "
    "retention, benchmarks, quality signals, anomalies, and improvement suggestions.",
)
async def get_tool_dashboard(
    tool_id: str = Path(..., description="Tool UUID"),
    period: str = Query("7d", pattern="^(24h|7d|30d)$", description="Time period: 24h, 7d, or 30d"),
    current_user_ctx: dict = Depends(get_current_user_with_permissions),
) -> DashboardResponse:
    """Build and return the owner dashboard for a tool."""
    if not settings.dashboard_enabled:
        raise HTTPException(status_code=status.HTTP_403_FORBIDDEN, detail="Dashboard is disabled")

    from mcpgateway.db import fresh_db_session  # pylint: disable=import-outside-toplevel
    from mcpgateway.services.dashboard_service import get_dashboard_service  # pylint: disable=import-outside-toplevel

    try:
        svc = get_dashboard_service()
        with fresh_db_session() as db:
            data = svc.build_dashboard(db, tool_id, period)
        return DashboardResponse(**data)
    except Exception as e:
        logger.error(f"Failed to build dashboard for {tool_id}: {e}", exc_info=True)
        raise HTTPException(status_code=status.HTTP_500_INTERNAL_SERVER_ERROR, detail="Failed to build dashboard")


# ===================================
# Issue Reporting
# ===================================


class IssueReportRequest(BaseModel):
    """Request body for reporting a tool issue."""

    issue_type: str = Field(..., description="Issue type: error, performance, documentation, other")
    description: str = Field(..., min_length=1, max_length=2000, description="Issue description")
    severity: str = Field(default="medium", description="Severity: low, medium, high")


class IssueReportResponse(BaseModel):
    """Response for a created issue report."""

    id: str
    tool_id: str
    reporter_id: Optional[str] = None
    issue_type: str
    description: str
    severity: str
    status: str
    created_at: str


class IssueListResponse(BaseModel):
    """Response for listing tool issues."""

    issues: List[IssueReportResponse] = Field(default_factory=list)
    total_count: int = 0


@router.post(
    "/analytics/tools/{tool_id}/report",
    response_model=IssueReportResponse,
    status_code=status.HTTP_201_CREATED,
    summary="Report a tool issue",
    description="Submit a problem report for a tool. Notifies tool owner if alerting is configured.",
)
async def report_tool_issue(
    req: IssueReportRequest,
    tool_id: str = Path(..., description="Tool UUID"),
    current_user_ctx: dict = Depends(get_current_user_with_permissions),
) -> IssueReportResponse:
    """Create a tool issue report."""
    if not settings.issue_reporting_enabled:
        raise HTTPException(status_code=status.HTTP_403_FORBIDDEN, detail="Issue reporting is disabled")

    if req.issue_type not in ("error", "performance", "documentation", "other"):
        raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail="Invalid issue_type")
    if req.severity not in ("low", "medium", "high"):
        raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail="Invalid severity")

    from mcpgateway.db import ToolIssue, fresh_db_session  # pylint: disable=import-outside-toplevel

    user_email = current_user_ctx.get("email")

    try:
        with fresh_db_session() as db:
            issue = ToolIssue(
                tool_id=tool_id,
                reporter_id=user_email,
                issue_type=req.issue_type,
                description=req.description,
                severity=req.severity,
            )
            db.add(issue)
            db.flush()

            # Send notification if alerting is enabled
            if settings.alerting_enabled:
                try:
                    from mcpgateway.services.alerting_service import get_alerting_service  # pylint: disable=import-outside-toplevel

                    alerting = get_alerting_service()
                    await alerting.send_issue_notification(
                        db, tool_id, req.issue_type, req.description, req.severity
                    )
                except Exception as e:
                    logger.warning(f"Failed to send issue notification: {e}")

            db.commit()

            return IssueReportResponse(
                id=issue.id,
                tool_id=issue.tool_id,
                reporter_id=issue.reporter_id,
                issue_type=issue.issue_type,
                description=issue.description,
                severity=issue.severity,
                status=issue.status,
                created_at=issue.created_at.isoformat(),
            )

    except HTTPException:
        raise
    except Exception as e:
        logger.error(f"Failed to create issue report: {e}", exc_info=True)
        raise HTTPException(status_code=status.HTTP_500_INTERNAL_SERVER_ERROR, detail="Failed to create issue report")


@router.get(
    "/analytics/tools/{tool_id}/issues",
    response_model=IssueListResponse,
    summary="List tool issues",
    description="List reported issues for a tool.",
)
async def list_tool_issues(
    tool_id: str = Path(..., description="Tool UUID"),
    status_filter: Optional[str] = Query(None, alias="status", description="Filter by status (open/investigating/resolved)"),
    limit: int = Query(50, ge=1, le=200),
    offset: int = Query(0, ge=0),
    current_user_ctx: dict = Depends(get_current_user_with_permissions),
) -> IssueListResponse:
    """List issues reported for a tool."""
    from mcpgateway.db import ToolIssue, fresh_db_session  # pylint: disable=import-outside-toplevel

    try:
        with fresh_db_session() as db:
            query = db.query(ToolIssue).filter(ToolIssue.tool_id == tool_id)
            if status_filter:
                query = query.filter(ToolIssue.status == status_filter)

            total = query.count()
            issues = query.order_by(ToolIssue.created_at.desc()).offset(offset).limit(limit).all()

            return IssueListResponse(
                issues=[
                    IssueReportResponse(
                        id=i.id,
                        tool_id=i.tool_id,
                        reporter_id=i.reporter_id,
                        issue_type=i.issue_type,
                        description=i.description,
                        severity=i.severity,
                        status=i.status,
                        created_at=i.created_at.isoformat(),
                    )
                    for i in issues
                ],
                total_count=total,
            )
    except Exception as e:
        logger.error(f"Failed to list tool issues: {e}", exc_info=True)
        raise HTTPException(status_code=status.HTTP_500_INTERNAL_SERVER_ERROR, detail="Failed to list issues")
