"""Protected FastAPI routes for Platform Admin user & staff management."""

from __future__ import annotations

from typing import Literal
from uuid import UUID

from fastapi import APIRouter, Depends, Query

from app.core.auth import AuthenticatedCitizen, get_current_citizen
from app.core.config import Settings, get_settings
from app.schemas.admin import (
    AdminAppointOfficerRequest,
    AdminInviteOfficerRequest,
    AdminOfficerActionResponse,
    AdminOptionsResponse,
    AdminSessionStatusResponse,
    AdminSummaryResponse,
    AdminUnstaffedScopesResponse,
    AdminUserDetailResponse,
    AdminUserListResponse,
)
from app.services.admin_service import (
    appoint_existing_officer,
    get_admin_options,
    get_admin_summary,
    get_admin_unstaffed_scopes,
    get_admin_user_by_id,
    invite_and_appoint_officer,
    list_admin_users,
    verify_admin_session,
)

router = APIRouter(prefix="/admin", tags=["admin"])


@router.get("/me", response_model=AdminSessionStatusResponse)
def get_admin_me(
    actor: AuthenticatedCitizen = Depends(get_current_citizen),
    settings: Settings = Depends(get_settings),
) -> AdminSessionStatusResponse:
    """Confirm the authenticated caller is an active platform administrator."""
    return verify_admin_session(actor, settings)


@router.get("/summary", response_model=AdminSummaryResponse)
def get_summary(
    actor: AuthenticatedCitizen = Depends(get_current_citizen),
    settings: Settings = Depends(get_settings),
) -> AdminSummaryResponse:
    """Return effective user, staff, officer, platform admin, and unstaffed scope counts."""
    return get_admin_summary(actor, settings)


@router.get("/users", response_model=AdminUserListResponse)
def list_users(
    user_type: Literal[
        "all", "staff", "citizen", "officer", "supervisor", "dept_admin", "admin"
    ] = Query(default="all"),
    officer_status: Literal["all", "active", "expired", "inactive", "pending"] = Query(
        default="all"
    ),
    department_id: UUID | None = Query(default=None),
    jurisdiction_id: UUID | None = Query(default=None),
    search: str | None = Query(default=None, max_length=120),
    limit: int = Query(default=20, ge=1, le=100),
    offset: int = Query(default=0, ge=0),
    actor: AuthenticatedCitizen = Depends(get_current_citizen),
    settings: Settings = Depends(get_settings),
) -> AdminUserListResponse:
    """List and filter deduplicated users and staff with intersecting scope filters."""
    return list_admin_users(
        actor,
        settings,
        user_type=user_type,
        officer_status=officer_status,
        department_id=department_id,
        jurisdiction_id=jurisdiction_id,
        search=search,
        limit=limit,
        offset=offset,
    )


@router.get("/users/{user_id}", response_model=AdminUserDetailResponse)
def get_user_by_id(
    user_id: UUID,
    actor: AuthenticatedCitizen = Depends(get_current_citizen),
    settings: Settings = Depends(get_settings),
) -> AdminUserDetailResponse:
    """Return a single registered user with all assignments & audit history (no 100-row scan)."""
    return get_admin_user_by_id(actor, user_id, settings)


@router.get("/options", response_model=AdminOptionsResponse)
def list_options(
    actor: AuthenticatedCitizen = Depends(get_current_citizen),
    settings: Settings = Depends(get_settings),
) -> AdminOptionsResponse:
    """Return department and jurisdiction dropdown options with authoritative mappings."""
    return get_admin_options(actor, settings)


@router.get("/unstaffed-scopes", response_model=AdminUnstaffedScopesResponse)
def list_unstaffed_scopes(
    limit: int = Query(default=50, ge=1, le=200),
    actor: AuthenticatedCitizen = Depends(get_current_citizen),
    settings: Settings = Depends(get_settings),
) -> AdminUnstaffedScopesResponse:
    """Return mapped department/jurisdiction pairs without any effective active staff member."""
    return get_admin_unstaffed_scopes(actor, settings, limit=limit)


@router.post("/officers/appoint", response_model=AdminOfficerActionResponse)
def appoint_officer(
    payload: AdminAppointOfficerRequest,
    actor: AuthenticatedCitizen = Depends(get_current_citizen),
    settings: Settings = Depends(get_settings),
) -> AdminOfficerActionResponse:
    """Assign an existing registered user to a department/jurisdiction staff role."""
    return appoint_existing_officer(actor, payload, settings)


@router.post("/officers/invite", response_model=AdminOfficerActionResponse)
def invite_officer(
    payload: AdminInviteOfficerRequest,
    actor: AuthenticatedCitizen = Depends(get_current_citizen),
    settings: Settings = Depends(get_settings),
) -> AdminOfficerActionResponse:
    """Invite a new user by email via Supabase Auth Admin API and assign a staff role."""
    return invite_and_appoint_officer(actor, payload, settings)
