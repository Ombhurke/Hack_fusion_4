"""B10: Supervisor Operations Dashboard & 21-Day Geographic Problem Intelligence."""

from __future__ import annotations

from enum import StrEnum
from typing import Literal

from fastapi import HTTPException, status
from pydantic import BaseModel, Field

from app.features.ai_case.metrics_service import (
    CaseMetricsSummary,
    build_case_metrics_summary,
)
from app.features.ai_case.runtime import (
    ActorScope,
    CaseExecutionContext,
    CaseIntelligenceOrchestrator,
)

MIN_PRIVACY_CELL_COUNT = 5


class ProblemMapState(StrEnum):
    GREEN = "green"  # Resolved within last 21 days
    BLUE = "blue"  # Active within SLA
    AMBER = "amber"  # Approaching deadline
    RED = "red"  # Overdue or critical
    GREY = "grey"  # Insufficient or unavailable data


class GeoClusterInput(BaseModel):
    """Aggregated operational cell input for 21-day geographic intelligence."""

    zone_code: str = Field(..., min_length=1, max_length=64)
    zone_name: str = Field(..., min_length=1, max_length=120)
    total_count: int = Field(..., ge=0)
    resolved_last_21d_count: int = Field(default=0, ge=0)
    active_within_sla_count: int = Field(default=0, ge=0)
    approaching_sla_count: int = Field(default=0, ge=0)
    overdue_or_critical_count: int = Field(default=0, ge=0)
    data_source_type: Literal["operational", "historical_demo"] = "operational"


class SupervisorDashboardRequest(BaseModel):
    """Input payload for B10 supervisor dashboard & geographic intelligence."""

    geo_clusters: list[GeoClusterInput] = Field(default_factory=list)
    include_historical_demo: bool = False


class SupervisorGeoCell(BaseModel):
    """Privacy-safe geographic intelligence cell."""

    zone_code: str
    zone_name: str
    map_state: ProblemMapState
    display_count: int | None
    suppressed_for_privacy: bool
    data_source_type: Literal["operational", "historical_demo"]
    geometry_source: Literal["verified_catalogue_only"] = "verified_catalogue_only"


class SupervisorOperationsDashboard(BaseModel):
    """B10 Supervisor Case-Operation AI Dashboard (B-owned)."""

    case_ai_metrics: CaseMetricsSummary
    geo_cells: list[SupervisorGeoCell]
    suppressed_cells_count: int
    privacy_min_threshold: int = MIN_PRIVACY_CELL_COUNT
    combined_a_b_notice: str = (
        "B-owned case-operation metrics only; combined A+B view is handled by INT-AI-01."
    )


def _compute_map_state(cluster: GeoClusterInput) -> ProblemMapState:
    if cluster.total_count < MIN_PRIVACY_CELL_COUNT:
        return ProblemMapState.GREY
    if cluster.overdue_or_critical_count > 0:
        return ProblemMapState.RED
    if cluster.approaching_sla_count > 0:
        return ProblemMapState.AMBER
    if cluster.active_within_sla_count > 0:
        return ProblemMapState.BLUE
    # Only green if all/majority resolved in last 21 days with zero active/overdue cases.
    if cluster.resolved_last_21d_count > 0:
        return ProblemMapState.GREEN
    return ProblemMapState.GREY


def build_supervisor_dashboard(
    orchestrator: CaseIntelligenceOrchestrator,
    req: SupervisorDashboardRequest,
    context: CaseExecutionContext,
) -> SupervisorOperationsDashboard:
    """Build privacy-filtered B10 supervisor dashboard for authorised supervisors."""
    if context.actor_scope not in {ActorScope.SUPERVISOR, ActorScope.OFFICER}:
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail="Supervisor or authorised officer scope required for B10 dashboard.",
        )

    metrics = build_case_metrics_summary(orchestrator)
    cells: list[SupervisorGeoCell] = []
    suppressed = 0

    for cluster in req.geo_clusters:
        if cluster.data_source_type == "historical_demo" and not req.include_historical_demo:
            continue
        is_suppressed = cluster.total_count < MIN_PRIVACY_CELL_COUNT
        if is_suppressed:
            suppressed += 1
        cells.append(
            SupervisorGeoCell(
                zone_code=cluster.zone_code,
                zone_name=cluster.zone_name,
                map_state=_compute_map_state(cluster),
                display_count=None if is_suppressed else cluster.total_count,
                suppressed_for_privacy=is_suppressed,
                data_source_type=cluster.data_source_type,
            )
        )

    return SupervisorOperationsDashboard(
        case_ai_metrics=metrics,
        geo_cells=cells,
        suppressed_cells_count=suppressed,
    )
