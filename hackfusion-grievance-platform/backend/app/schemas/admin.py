"""Pydantic schemas for LokSuno Platform Admin user & staff management."""

from __future__ import annotations

from datetime import datetime
from typing import Literal
from uuid import UUID

from pydantic import BaseModel, Field

StaffRole = Literal["officer", "supervisor", "admin"]
EffectiveAssignmentStatus = Literal["active", "expired", "revoked"]


class AdminSessionStatusResponse(BaseModel):
    is_admin: bool = True
    user_id: UUID
    email: str | None = None


class AdminSummaryResponse(BaseModel):
    total_users: int
    total_officers: int
    active_officers: int
    total_staff: int | None = None
    active_staff: int | None = None
    platform_admins: int | None = None
    pending_invites: int | None = None
    unstaffed_scopes: int | None = None


class AdminStaffAssignmentItem(BaseModel):
    id: UUID
    role: StaffRole
    department_id: UUID
    department_name: str
    jurisdiction_id: UUID | None = None
    jurisdiction_name: str | None = None
    is_active: bool
    expires_at: datetime | None = None
    effective_status: EffectiveAssignmentStatus
    created_at: datetime
    updated_at: datetime


class AdminProvisioningAuditItem(BaseModel):
    id: UUID
    admin_user_id: UUID
    assigned_role: StaffRole
    department_id: UUID | None = None
    action: Literal["ASSIGN", "REVOKE", "PROMOTE", "DEMOTE"]
    reason: str
    created_at: datetime


class AdminUserListItem(BaseModel):
    user_id: UUID
    display_name: str
    email: str
    user_type: Literal["Admin", "Citizen", "Officer"]
    is_platform_admin: bool = False
    staff_roles: list[StaffRole] = Field(default_factory=list)
    department_id: UUID | None = None
    department_name: str | None = None
    jurisdiction_id: UUID | None = None
    jurisdiction_name: str | None = None
    assigned_departments: list[str] = Field(default_factory=list)
    assignment_count: int = 0
    status: Literal["Active", "Expired", "Inactive", "Pending"]
    assignment_id: UUID | None = None
    assignments: list[AdminStaffAssignmentItem] = Field(default_factory=list)
    created_at: datetime


class AdminUserDetailResponse(AdminUserListItem):
    audit_history: list[AdminProvisioningAuditItem] = Field(default_factory=list)


class AdminUserListResponse(BaseModel):
    items: list[AdminUserListItem]
    total: int
    limit: int
    offset: int


class AdminDepartmentOption(BaseModel):
    id: UUID
    source_department_id: str
    department_name: str
    jurisdiction_ids: list[UUID] = Field(default_factory=list)


class AdminJurisdictionOption(BaseModel):
    id: UUID
    jurisdiction_code: str
    name: str
    jurisdiction_level: str


class AdminOptionsResponse(BaseModel):
    departments: list[AdminDepartmentOption]
    jurisdictions: list[AdminJurisdictionOption]


class AdminUnstaffedScopeItem(BaseModel):
    department_id: UUID
    department_name: str
    jurisdiction_id: UUID
    jurisdiction_name: str


class AdminUnstaffedScopesResponse(BaseModel):
    items: list[AdminUnstaffedScopeItem]
    total: int


class AdminAppointOfficerRequest(BaseModel):
    user_id: UUID
    source_department_id: str = Field(..., min_length=1, max_length=64)
    jurisdiction_code: str | None = Field(default=None, max_length=64)
    role: StaffRole = "officer"
    expires_at: datetime | None = None
    reason: str | None = Field(default=None, max_length=500)


class AdminInviteOfficerRequest(BaseModel):
    email: str = Field(..., min_length=3, max_length=320)
    display_name: str | None = Field(default=None, max_length=120)
    source_department_id: str = Field(..., min_length=1, max_length=64)
    jurisdiction_code: str | None = Field(default=None, max_length=64)
    role: StaffRole = "officer"
    expires_at: datetime | None = None
    reason: str | None = Field(default=None, max_length=500)


class AdminOfficerActionResponse(BaseModel):
    assignment_id: UUID
    user_id: UUID
    email: str | None = None
    role: StaffRole = "officer"
    expires_at: datetime | None = None
    status: Literal["APPOINTED", "INVITED_AND_APPOINTED"]
    message: str
