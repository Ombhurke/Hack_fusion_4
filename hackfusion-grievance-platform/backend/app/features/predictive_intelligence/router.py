"""FastAPI officer-only read-only routes for Predictive Intelligence.

All endpoints require an authenticated active officer or platform admin and strictly enforce
department/jurisdiction scope server-side via PostgreSQL RLS. Citizen tokens are rejected (403).
"""

from __future__ import annotations

import uuid

from fastapi import APIRouter, Depends, HTTPException, Query, status

from app.core.auth import AuthenticatedCitizen, get_current_citizen
from app.core.config import Settings, get_settings
from app.core.database import open_rls_transaction
from app.features.predictive_intelligence.schemas import (
    CaseRiskResponse,
    DepartmentDemandResponse,
    HotspotsResponse,
    ModelsHealthResponse,
    PreventiveRecommendationsResponse,
    SourceKind,
)
from app.features.predictive_intelligence.service import (
    PredictiveIntelligenceService,
    build_predictive_intelligence_service,
)

router = APIRouter(prefix="/officer/predictive", tags=["predictive-intelligence"])


def get_predictive_service(
    settings: Settings = Depends(get_settings),
) -> PredictiveIntelligenceService:
    return build_predictive_intelligence_service(settings)


def _resolve_staff_scope(
    actor: AuthenticatedCitizen,
    settings: Settings,
    *,
    requested_department_code: str | None = None,
) -> tuple[bool, set[str], list[uuid.UUID]]:
    """Return (is_admin, allowed_dept_codes, allowed_dept_uuids) or raise 403."""
    with open_rls_transaction(actor.user_id, settings) as conn:
        rows = conn.execute(
            """
            SELECT sa.role, sa.department_id, d.source_department_id
            FROM app.staff_assignments sa
            LEFT JOIN app.departments d ON d.id = sa.department_id
            WHERE sa.user_id = %s
              AND sa.is_active = true
              AND sa.role IN ('officer', 'admin')
            """,
            (actor.user_id,),
        ).fetchall()
    if not rows:
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail="Active officer or admin role required for Predictive Intelligence.",
        )
    is_admin = any(str(r[0]) == "admin" for r in rows)
    dept_codes = {str(r[2]).upper() for r in rows if r[2]}
    dept_uuids = [r[1] for r in rows if r[1] is not None]
    if requested_department_code and not is_admin:
        req = requested_department_code.strip().upper()
        if req not in dept_codes:
            raise HTTPException(
                status_code=status.HTTP_403_FORBIDDEN,
                detail=f"Not authorized for department '{req}'.",
            )
    return is_admin, dept_codes, dept_uuids


@router.get("/cases/{ref}/risk", response_model=CaseRiskResponse)
def get_case_predictive_risk(
    ref: str,
    include_reasons: bool = Query(default=True),
    actor: AuthenticatedCitizen = Depends(get_current_citizen),
    settings: Settings = Depends(get_settings),
    svc: PredictiveIntelligenceService = Depends(get_predictive_service),
) -> CaseRiskResponse:
    """Return deterministic SLA state + optional SYNTHETIC_DEMO ML breach probability."""
    is_admin, _codes, dept_uuids = _resolve_staff_scope(actor, settings)
    pinned_dept = None if is_admin else (dept_uuids[0] if len(dept_uuids) == 1 else None)
    result = svc.get_case_risk(
        actor_user_id=actor.user_id,
        grievance_ref_or_id=ref,
        pinned_department_id=pinned_dept,
        include_reasons=include_reasons,
    )
    if result is None:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail="Grievance not found within authorized department scope.",
        )
    return result


@router.get("/hotspots", response_model=HotspotsResponse)
def get_predictive_hotspots(
    department_id: str | None = Query(default=None, max_length=32),
    category_id: str | None = Query(default=None, max_length=32),
    window_days: int = Query(default=365, ge=7, le=1825),
    geography_scope: str = Query(default="authorized_scope", max_length=64),
    source_kind: SourceKind = Query(default="SYNTHETIC_DEMO"),
    min_cell_threshold: int = Query(default=3, ge=3, le=50),
    limit: int = Query(default=12, ge=1, le=50),
    actor: AuthenticatedCitizen = Depends(get_current_citizen),
    settings: Settings = Depends(get_settings),
    svc: PredictiveIntelligenceService = Depends(get_predictive_service),
) -> HotspotsResponse:
    """Return k-suppressed hotspot clusters excluding sensitive/identity-hidden cases."""
    is_admin, dept_codes, _uuids = _resolve_staff_scope(
        actor, settings, requested_department_code=department_id
    )
    effective_dept = department_id
    if not effective_dept and not is_admin and len(dept_codes) == 1:
        effective_dept = next(iter(dept_codes))
    return svc.get_hotspots(
        actor_user_id=actor.user_id,
        department_code=effective_dept,
        category_id=category_id,
        window_days=window_days,
        geography_scope=geography_scope,
        source_kind=source_kind,
        min_cell_threshold=min_cell_threshold,
        limit=limit,
    )


@router.get("/departments/{department_id}/demand", response_model=DepartmentDemandResponse)
def get_department_demand_forecast(
    department_id: str,
    horizon_days: int = Query(default=14, ge=1, le=90),
    geography_scope: str = Query(default="department_all", max_length=64),
    source_kind: SourceKind = Query(default="SYNTHETIC_DEMO"),
    actor: AuthenticatedCitizen = Depends(get_current_citizen),
    settings: Settings = Depends(get_settings),
    svc: PredictiveIntelligenceService = Depends(get_predictive_service),
) -> DepartmentDemandResponse:
    """Return descriptive demand trend or INSUFFICIENT_DATA when history is sparse."""
    _resolve_staff_scope(actor, settings, requested_department_code=department_id)
    return svc.get_department_demand(
        department_code=department_id,
        horizon_days=horizon_days,
        geography_scope=geography_scope,
        source_kind=source_kind,
        actor_user_id=actor.user_id,
    )


@router.get("/recommendations", response_model=PreventiveRecommendationsResponse)
def get_preventive_recommendations(
    department_id: str | None = Query(default=None, max_length=32),
    geography_scope: str = Query(default="authorized_scope", max_length=64),
    source_kind: SourceKind = Query(default="SYNTHETIC_DEMO"),
    limit: int = Query(default=8, ge=1, le=30),
    actor: AuthenticatedCitizen = Depends(get_current_citizen),
    settings: Settings = Depends(get_settings),
    svc: PredictiveIntelligenceService = Depends(get_predictive_service),
) -> PreventiveRecommendationsResponse:
    """Return read-only candidate preventive inspection recommendations."""
    is_admin, dept_codes, _uuids = _resolve_staff_scope(
        actor, settings, requested_department_code=department_id
    )
    effective_dept = department_id
    if not effective_dept and not is_admin and len(dept_codes) == 1:
        effective_dept = next(iter(dept_codes))
    return svc.get_preventive_recommendations(
        actor_user_id=actor.user_id,
        department_code=effective_dept,
        geography_scope=geography_scope,
        source_kind=source_kind,
        limit=limit,
    )


@router.get("/models", response_model=ModelsHealthResponse)
def get_predictive_models(
    model_name: str | None = Query(default=None, max_length=64),
    actor: AuthenticatedCitizen = Depends(get_current_citizen),
    settings: Settings = Depends(get_settings),
    svc: PredictiveIntelligenceService = Depends(get_predictive_service),
) -> ModelsHealthResponse:
    """Return model provenance, checksum verification, metrics, and release-gate status."""
    _resolve_staff_scope(actor, settings)
    return svc.get_model_health(model_name=model_name)
