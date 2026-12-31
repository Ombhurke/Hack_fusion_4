"""FastAPI router for LokSuno Nyaya Module 2 (Coordination Unit, Assignment & Directory).

Strictly enforces:
- Feature-flag fail-closed gating (`nyaya_module2_enabled`).
- Live external referrals remain DISABLED (`nyaya_live_referrals_enabled=False`).
- Admin configuration of officer profiles does NOT grant confidential complaint access.
- Directory management privileges do NOT grant confidential complaint access.
"""

from __future__ import annotations

import uuid
from typing import Any

from fastapi import APIRouter, Depends, HTTPException, Query, status
from pydantic import BaseModel, Field

from app.core.auth import AuthenticatedCitizen, get_current_citizen
from app.core.config import Settings, get_settings
from app.features.nyaya.assignment import NyayaCoordinationUnitService
from app.features.nyaya.directory import NyayaReferralDirectoryService
from app.features.nyaya.module2_schemas import (
    AssignmentDecisionResult,
    AssignmentRecordView,
    AssignmentRequest,
    ConflictDeclarationRequest,
    ConflictRecordView,
    Module3CaseContext,
    NyayaOfficerProfileConfig,
    NyayaOfficerProfileView,
    PartnerImportPreviewResult,
    PrivateCaseNoteCreate,
    PrivateCaseNoteView,
    ReferralPartnerCreate,
    ReferralPartnerView,
)
from app.features.nyaya.service import NyayaProtectedCaseService, get_nyaya_service

router = APIRouter(prefix="/nyaya/coordination", tags=["nyaya-module-2"])

_COORD_SINGLETON: NyayaCoordinationUnitService | None = None
_DIR_SINGLETON = NyayaReferralDirectoryService(seed_synthetic=True, use_postgres=False)


def get_coordination_service(
    case_svc: NyayaProtectedCaseService = Depends(get_nyaya_service),
) -> NyayaCoordinationUnitService:
    global _COORD_SINGLETON
    if _COORD_SINGLETON is None:
        _COORD_SINGLETON = NyayaCoordinationUnitService(case_svc, use_postgres=True)
    return _COORD_SINGLETON


def get_directory_service() -> NyayaReferralDirectoryService:
    global _DIR_SINGLETON
    if not getattr(_DIR_SINGLETON, "_use_postgres", False):
        _DIR_SINGLETON = NyayaReferralDirectoryService(seed_synthetic=False, use_postgres=True)
    return _DIR_SINGLETON


def _require_module2(settings: Settings) -> None:
    if not getattr(settings, "nyaya_module2_enabled", False):
        raise HTTPException(
            status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
            detail={
                "error_code": "NYAYA_MODULE2_DISABLED",
                "message": "Nyaya Module 2 coordination unit is disabled until verified.",
            },
        )


def _require_directory_access(
    actor: AuthenticatedCitizen,
    coord: NyayaCoordinationUnitService,
) -> None:
    profile = coord.get_officer_profile(actor.user_id)
    if (
        profile is None
        or not profile.is_active
        or not (profile.can_handle_sensitive_cases or profile.can_manage_directory)
    ):
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail="Active sensitive-case officer or directory manager permission required.",
        )


class PartnerCsvImportRequest(BaseModel):
    csv_text: str = Field(..., min_length=10, max_length=500_000)
    commit: bool = False


# ---------------------------------------------------------------------------
# Officer configuration (does NOT grant complaint access to admins)
# ---------------------------------------------------------------------------
@router.post("/officers", response_model=NyayaOfficerProfileView)
def configure_nyaya_officer(
    payload: NyayaOfficerProfileConfig,
    _actor: AuthenticatedCitizen = Depends(get_current_citizen),
    settings: Settings = Depends(get_settings),
    coord: NyayaCoordinationUnitService = Depends(get_coordination_service),
) -> NyayaOfficerProfileView:
    _require_module2(settings)
    return coord.upsert_officer_profile(payload)


@router.get("/officers", response_model=list[NyayaOfficerProfileView])
def list_nyaya_officers(
    _actor: AuthenticatedCitizen = Depends(get_current_citizen),
    settings: Settings = Depends(get_settings),
    coord: NyayaCoordinationUnitService = Depends(get_coordination_service),
) -> list[NyayaOfficerProfileView]:
    _require_module2(settings)
    return coord.list_officer_profiles()


# ---------------------------------------------------------------------------
# Conflicts, deterministic assignment & reassignment
# ---------------------------------------------------------------------------
@router.post("/conflicts", response_model=ConflictRecordView, status_code=status.HTTP_201_CREATED)
def declare_case_conflict(
    payload: ConflictDeclarationRequest,
    actor: AuthenticatedCitizen = Depends(get_current_citizen),
    settings: Settings = Depends(get_settings),
    coord: NyayaCoordinationUnitService = Depends(get_coordination_service),
) -> ConflictRecordView:
    _require_module2(settings)
    return coord.declare_conflict(actor_user_id=actor.user_id, payload=payload)


@router.post("/assignments", response_model=AssignmentDecisionResult)
def assign_protected_case(
    payload: AssignmentRequest,
    actor: AuthenticatedCitizen = Depends(get_current_citizen),
    settings: Settings = Depends(get_settings),
    coord: NyayaCoordinationUnitService = Depends(get_coordination_service),
) -> AssignmentDecisionResult:
    _require_module2(settings)
    try:
        return coord.assign_case(payload, actor_user_id=actor.user_id)
    except KeyError as exc:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail=str(exc)) from exc


@router.get("/cases/{protected_case_id}/assignments", response_model=list[AssignmentRecordView])
def get_case_assignment_history(
    protected_case_id: uuid.UUID,
    actor: AuthenticatedCitizen = Depends(get_current_citizen),
    settings: Settings = Depends(get_settings),
    coord: NyayaCoordinationUnitService = Depends(get_coordination_service),
) -> list[AssignmentRecordView]:
    _require_module2(settings)
    if not coord.is_assigned_authorized_officer(
        protected_case_id=protected_case_id,
        officer_user_id=actor.user_id,
    ):
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail="Only the assigned authorized sensitive-case officer may view assignment history.",
        )
    return coord.get_assignment_history(protected_case_id)


# ---------------------------------------------------------------------------
# Authorized officer workspace queue, private notes & Module 3 handoff read
# ---------------------------------------------------------------------------
@router.get("/my-assigned-cases")
def get_my_assigned_cases(
    actor: AuthenticatedCitizen = Depends(get_current_citizen),
    settings: Settings = Depends(get_settings),
    coord: NyayaCoordinationUnitService = Depends(get_coordination_service),
) -> dict[str, Any]:
    _require_module2(settings)
    try:
        items = coord.list_officer_assigned_cases(actor.user_id)
    except PermissionError as exc:
        raise HTTPException(status_code=status.HTTP_403_FORBIDDEN, detail=str(exc)) from exc
    return {"items": items, "live_referrals_enabled": False}


@router.post(
    "/cases/{protected_case_id}/notes",
    response_model=PrivateCaseNoteView,
    status_code=status.HTTP_201_CREATED,
)
def add_case_private_note(
    protected_case_id: uuid.UUID,
    payload: PrivateCaseNoteCreate,
    actor: AuthenticatedCitizen = Depends(get_current_citizen),
    settings: Settings = Depends(get_settings),
    coord: NyayaCoordinationUnitService = Depends(get_coordination_service),
) -> PrivateCaseNoteView:
    _require_module2(settings)
    try:
        return coord.add_private_note(
            protected_case_id=protected_case_id,
            officer_user_id=actor.user_id,
            note_text=payload.note_text,
        )
    except PermissionError as exc:
        raise HTTPException(status_code=status.HTTP_403_FORBIDDEN, detail=str(exc)) from exc


@router.get("/cases/{protected_case_id}/notes", response_model=list[PrivateCaseNoteView])
def list_case_private_notes(
    protected_case_id: uuid.UUID,
    actor: AuthenticatedCitizen = Depends(get_current_citizen),
    settings: Settings = Depends(get_settings),
    coord: NyayaCoordinationUnitService = Depends(get_coordination_service),
) -> list[PrivateCaseNoteView]:
    _require_module2(settings)
    try:
        return coord.list_private_notes(
            protected_case_id=protected_case_id,
            officer_user_id=actor.user_id,
        )
    except PermissionError as exc:
        raise HTTPException(status_code=status.HTTP_403_FORBIDDEN, detail=str(exc)) from exc


@router.get("/cases/{protected_case_id}/module3-context", response_model=Module3CaseContext)
def get_module3_case_context(
    protected_case_id: uuid.UUID,
    actor: AuthenticatedCitizen = Depends(get_current_citizen),
    settings: Settings = Depends(get_settings),
    coord: NyayaCoordinationUnitService = Depends(get_coordination_service),
    directory: NyayaReferralDirectoryService = Depends(get_directory_service),
) -> Module3CaseContext:
    _require_module2(settings)
    if not coord.is_assigned_authorized_officer(
        protected_case_id=protected_case_id,
        officer_user_id=actor.user_id,
    ):
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail="Only the assigned authorized sensitive-case officer may read Module 3 context.",
        )
    case = coord._cases._cases_by_id.get(protected_case_id)
    active = coord._active_by_case.get(protected_case_id)
    if case is None or active is None:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Case not found.")
    eligible_count = 0
    for lbl in case.concern_labels:
        eligible_count += len(directory.search_partners(concern_type=lbl, only_active=True))
    return Module3CaseContext(
        protected_case_id=case.case_id,
        tracking_ref=case.tracking_ref,
        routing_track=case.routing_track,
        concern_labels=list(case.concern_labels),  # type: ignore[arg-type]
        safety_level=case.safety_level,  # type: ignore[arg-type]
        assigned_officer_user_id=active.officer_user_id,
        assignment_id=active.assignment_id,
        eligible_partner_count=eligible_count,
        live_referrals_enabled=False,
    )


# ---------------------------------------------------------------------------
# Referral Partner Directory (management does NOT grant complaint access)
# ---------------------------------------------------------------------------
@router.get("/partners", response_model=list[ReferralPartnerView])
def search_referral_partners(
    jurisdiction: str | None = Query(default=None),
    concern_type: str | None = Query(default=None),
    partner_class: str | None = Query(default=None),
    verification_status: str | None = Query(default=None),
    data_origin: str | None = Query(default=None),
    only_active: bool = Query(default=True),
    only_live_eligible: bool = Query(default=False),
    actor: AuthenticatedCitizen = Depends(get_current_citizen),
    settings: Settings = Depends(get_settings),
    coord: NyayaCoordinationUnitService = Depends(get_coordination_service),
    directory: NyayaReferralDirectoryService = Depends(get_directory_service),
) -> list[ReferralPartnerView]:
    _require_module2(settings)
    _require_directory_access(actor, coord)
    return directory.search_partners(
        jurisdiction=jurisdiction,
        concern_type=concern_type,
        partner_class=partner_class,
        verification_status=verification_status,
        data_origin=data_origin,
        only_active=only_active,
        only_live_eligible=only_live_eligible,
    )


@router.post("/partners", response_model=ReferralPartnerView, status_code=status.HTTP_201_CREATED)
def upsert_referral_partner(
    payload: ReferralPartnerCreate,
    actor: AuthenticatedCitizen = Depends(get_current_citizen),
    settings: Settings = Depends(get_settings),
    coord: NyayaCoordinationUnitService = Depends(get_coordination_service),
    directory: NyayaReferralDirectoryService = Depends(get_directory_service),
) -> ReferralPartnerView:
    _require_module2(settings)
    profile = coord.get_officer_profile(actor.user_id)
    if profile is None or not profile.is_active or not profile.can_manage_directory:
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail="Active directory manager permission required.",
        )
    try:
        return directory.upsert_partner(payload, actor_user_id=actor.user_id)
    except ValueError as exc:
        raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail=str(exc)) from exc


@router.post("/partners/import-csv", response_model=PartnerImportPreviewResult)
def import_referral_partners_csv(
    payload: PartnerCsvImportRequest,
    actor: AuthenticatedCitizen = Depends(get_current_citizen),
    settings: Settings = Depends(get_settings),
    coord: NyayaCoordinationUnitService = Depends(get_coordination_service),
    directory: NyayaReferralDirectoryService = Depends(get_directory_service),
) -> PartnerImportPreviewResult:
    _require_module2(settings)
    profile = coord.get_officer_profile(actor.user_id)
    if profile is None or not profile.is_active or not profile.can_manage_directory:
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail="Active directory manager permission required.",
        )
    return directory.import_csv(
        payload.csv_text,
        commit=payload.commit,
        actor_user_id=actor.user_id,
    )
