"""Pydantic contracts for Phase 3 database-backed classification, policy review & dispatch."""

from __future__ import annotations

import math
from datetime import UTC, datetime
from typing import Any, Literal
from uuid import UUID

from pydantic import BaseModel, ConfigDict, Field, field_validator

ClassificationStatus = Literal["PENDING", "VALIDATED", "NEEDS_REVIEW", "FAILED"]
ValidationOutcome = Literal[
    "VALIDATED",
    "INVALID_MAPPING",
    "AMBIGUOUS",
    "POLICY_RESTRICTED",
    "PROVIDER_FAILURE",
]
DispatchStatus = Literal[
    "NOT_ELIGIBLE",
    "DISPATCHED_TO_EMPLOYEE",
    "MANAGED_BY_V4_WORKFLOW",
    "EMPLOYEE_MISSING",
    "EMPLOYEE_UNPUBLISHED",
    "EMPLOYEE_PAUSED",
    "EMPLOYEE_SCOPE_MISMATCH",
    "FAILED",
]
HumanReviewStatus = Literal["NONE", "PENDING", "CONFIRMED", "CORRECTED"]
PriorityLevel = Literal["CRITICAL", "HIGH", "MEDIUM", "LOW"]


class CatalogueCategoryEntry(BaseModel):
    model_config = ConfigDict(extra="forbid")

    category_id: str
    category_name: str
    subcategory: str
    responsible_department_id: UUID
    source_department_id: str
    department_name: str
    service_scope: str = ""
    sla_days: int
    sensitive: bool
    identity_hiding: bool
    default_priority: PriorityLevel
    auto_resolution_allowed: bool
    policy_note: str = ""
    required_fields: list[str] = Field(default_factory=list)
    evidence_mode: str | None = None
    escalation_supervisor_hours: int = 24
    escalation_senior_hours: int = 12
    policy_version: str = "V1"


class CatalogueLocalRuleEntry(BaseModel):
    """Authoritative V2-V4 category+taluka override loaded from `app.policy_local_rules`."""

    model_config = ConfigDict(extra="forbid")

    category_id: str
    taluka_name: str
    jurisdiction_id: UUID | None = None
    department_id: UUID
    source_department_id: str
    department_name: str
    sla_days: int
    require_review: bool = False
    policy_version: str = "V4"


class CatalogueDepartmentEntry(BaseModel):
    model_config = ConfigDict(extra="forbid")

    department_id: UUID
    source_department_id: str
    department_name: str
    service_scope: str = ""
    jurisdiction_ids: list[UUID] = Field(default_factory=list)


class CatalogueJurisdictionEntry(BaseModel):
    model_config = ConfigDict(extra="forbid")

    id: UUID
    jurisdiction_code: str
    name: str
    jurisdiction_level: str


class CatalogueRoutingOverride(BaseModel):
    model_config = ConfigDict(extra="forbid")

    category_id: str
    jurisdiction_id: UUID | None = None
    target_department_id: UUID
    effective_from: datetime


class ClassificationCatalogue(BaseModel):
    """Authoritative live catalogue loaded from PostgreSQL reference tables."""

    model_config = ConfigDict(extra="forbid")

    catalogue_version: str
    policy_version: str = "V1"
    categories: list[CatalogueCategoryEntry]
    departments: list[CatalogueDepartmentEntry]
    jurisdictions: list[CatalogueJurisdictionEntry]
    routing_overrides: list[CatalogueRoutingOverride] = Field(default_factory=list)
    local_rules: list[CatalogueLocalRuleEntry] = Field(default_factory=list)

    def category_map(self) -> dict[str, CatalogueCategoryEntry]:
        return {c.category_id: c for c in self.categories}

    def department_by_code(self) -> dict[str, CatalogueDepartmentEntry]:
        return {d.source_department_id: d for d in self.departments}

    def department_by_id(self) -> dict[UUID, CatalogueDepartmentEntry]:
        return {d.department_id: d for d in self.departments}

    def jurisdiction_by_code(self) -> dict[str, CatalogueJurisdictionEntry]:
        return {j.jurisdiction_code: j for j in self.jurisdictions}

    def jurisdiction_by_id(self) -> dict[UUID, CatalogueJurisdictionEntry]:
        return {j.id: j for j in self.jurisdictions}

    def find_local_rule(
        self,
        category_id: str,
        jurisdiction_id: UUID | None = None,
        taluka_name: str | None = None,
    ) -> CatalogueLocalRuleEntry | None:
        """Look up the authoritative V2-V4 local rule for (category, taluka/jurisdiction)."""
        cid = (category_id or "").strip().upper()
        if not cid or not self.local_rules:
            return None
        resolved_taluka = (taluka_name or "").strip().lower()
        if not resolved_taluka and jurisdiction_id is not None:
            jur = self.jurisdiction_by_id().get(jurisdiction_id)
            if jur is not None:
                resolved_taluka = jur.name.strip().lower()
        # Prefer exact jurisdiction_id match when present, then case-insensitive taluka match.
        if jurisdiction_id is not None:
            for lr in self.local_rules:
                if lr.category_id.upper() == cid and lr.jurisdiction_id == jurisdiction_id:
                    return lr
        if resolved_taluka:
            for lr in self.local_rules:
                if lr.category_id.upper() == cid and lr.taluka_name.strip().lower() == resolved_taluka:
                    return lr
        return None

    def resolve_effective_policy(
        self,
        category_id: str,
        jurisdiction_id: UUID | None = None,
        taluka_name: str | None = None,
    ) -> dict[str, Any] | None:
        """Single canonical effective-policy lookup applying V2-V4 local rules over base."""
        cid = (category_id or "").strip().upper()
        cat = self.category_map().get(cid)
        if cat is None:
            return None
        lr = self.find_local_rule(cid, jurisdiction_id=jurisdiction_id, taluka_name=taluka_name)
        if lr is not None:
            eff_dept_id = lr.department_id
            eff_dept_code = lr.source_department_id
            eff_dept_name = lr.department_name
            eff_sla = lr.sla_days
            eff_auto = (
                cat.auto_resolution_allowed
                and not cat.sensitive
                and not cat.identity_hiding
                and not lr.require_review
            )
            local_applied = True
            local_require_review = bool(lr.require_review)
            p_ver = lr.policy_version or self.policy_version
            reasons = ["MASTER_CATEGORY_MATCHED", "LOCAL_RULE_OVERRIDE"]
            if local_require_review:
                reasons.append("LOCAL_RULE_REQUIRES_REVIEW")
        else:
            eff_dept_id = self.resolve_department_id(cid, jurisdiction_id, taluka_name=taluka_name) or cat.responsible_department_id
            d_entry = self.department_by_id().get(eff_dept_id)
            eff_dept_code = d_entry.source_department_id if d_entry else cat.source_department_id
            eff_dept_name = d_entry.department_name if d_entry else cat.department_name
            eff_sla = cat.sla_days
            eff_auto = cat.auto_resolution_allowed and not cat.sensitive and not cat.identity_hiding
            local_applied = False
            local_require_review = False
            p_ver = cat.policy_version or self.policy_version
            reasons = ["MASTER_CATEGORY_MATCHED"]
        if cat.sensitive:
            reasons.append("SENSITIVE_PROTECTION")
        if cat.identity_hiding:
            reasons.append("IDENTITY_HIDING_ENABLED")
        if not cat.auto_resolution_allowed:
            reasons.append("MASTER_REQUIRES_HUMAN_REVIEW")
        return {
            "category_id": cat.category_id,
            "department_id": eff_dept_id,
            "source_department_id": eff_dept_code,
            "department_name": eff_dept_name,
            "sla_days": eff_sla,
            "default_priority": cat.default_priority,
            "policy_note": cat.policy_note,
            "sensitive": cat.sensitive,
            "identity_hiding": cat.identity_hiding,
            "auto_resolution_allowed": eff_auto,
            "requires_human_review": not eff_auto,
            "local_rule_require_review": local_require_review,
            "required_fields": list(cat.required_fields),
            "evidence_mode": cat.evidence_mode,
            "escalation_supervisor_hours": cat.escalation_supervisor_hours,
            "escalation_senior_hours": cat.escalation_senior_hours,
            "local_rule_applied": local_applied,
            "reason_codes": reasons,
            "policy_version": p_ver,
        }

    def resolve_department_id(
        self,
        category_id: str,
        jurisdiction_id: UUID | None = None,
        taluka_name: str | None = None,
    ) -> UUID | None:
        # Authoritative V2-V4 local taluka rule always takes precedence over base category/overrides.
        lr = self.find_local_rule(category_id, jurisdiction_id=jurisdiction_id, taluka_name=taluka_name)
        if lr is not None:
            return lr.department_id
        now_ts = datetime.now(UTC)
        if jurisdiction_id is not None:
            jur_matches = [
                ov
                for ov in self.routing_overrides
                if ov.category_id == category_id
                and ov.jurisdiction_id == jurisdiction_id
                and (
                    ov.effective_from
                    if ov.effective_from.tzinfo
                    else ov.effective_from.replace(tzinfo=UTC)
                )
                <= now_ts
            ]
            if jur_matches:
                jur_matches.sort(key=lambda ov: ov.effective_from, reverse=True)
                return jur_matches[0].target_department_id
        cat_matches = [
            ov
            for ov in self.routing_overrides
            if ov.category_id == category_id
            and ov.jurisdiction_id is None
            and (
                ov.effective_from
                if ov.effective_from.tzinfo
                else ov.effective_from.replace(tzinfo=UTC)
            )
            <= now_ts
        ]
        if cat_matches:
            cat_matches.sort(key=lambda ov: ov.effective_from, reverse=True)
            return cat_matches[0].target_department_id
        cat = self.category_map().get(category_id)
        return cat.responsible_department_id if cat else None


class GrievanceClassificationInput(BaseModel):
    model_config = ConfigDict(extra="forbid")

    grievance_id: UUID
    tracking_ref: str
    grievance_version: int = 1
    title: str
    description: str
    broad_taluka: str | None = None
    broad_locality: str | None = None
    submitted_category_id: str | None = None
    submitted_department_id: UUID | None = None
    submitted_jurisdiction_id: UUID | None = None
    is_sensitive: bool = False
    identity_hiding: bool = False
    preferred_language: str = "en"


class ClassifierModelOutput(BaseModel):
    """Strict schema validated on raw model JSON output."""

    model_config = ConfigDict(extra="forbid")

    recommended_category_id: str | None = Field(default=None, max_length=64)
    recommended_subcategory: str | None = Field(default=None, max_length=120)
    recommended_department_code: str | None = Field(default=None, max_length=64)
    recommended_jurisdiction_code: str | None = Field(default=None, max_length=64)
    recommended_priority: PriorityLevel = "MEDIUM"
    rationale: str = Field(..., min_length=3, max_length=1000)
    uncertainty_reasons: list[str] = Field(default_factory=list)
    missing_details: list[str] = Field(default_factory=list)
    service_guidelines: list[str] = Field(default_factory=list)
    confidence: float | None = Field(default=None)

    @field_validator("confidence", mode="before")
    @classmethod
    def _validate_confidence_without_fabrication(cls, v: Any) -> float | None:
        if v is None or isinstance(v, bool):
            return None
        try:
            num = float(v)
        except TypeError, ValueError:
            return None
        if not math.isfinite(num) or num < 0.0 or num > 1.0:
            return None
        return num


class GrievanceTriageRunRecord(BaseModel):
    model_config = ConfigDict(extra="forbid")

    id: UUID
    grievance_id: UUID
    tracking_ref: str
    grievance_title: str
    grievance_status: str
    grievance_version: int
    current_category_id: str
    current_department_id: UUID
    current_department_code: str | None = None
    current_department_name: str | None = None
    current_jurisdiction_id: UUID | None = None
    current_jurisdiction_name: str | None = None
    is_sensitive: bool
    identity_hiding: bool
    workflow_run_id: UUID
    workflow_job_id: UUID | None = None
    correlation_id: UUID
    idempotency_key: str
    classification_status: ClassificationStatus
    provider_name: str | None = None
    model_name: str | None = None
    prompt_version: str
    catalogue_version: str
    policy_version: str
    recommended_category_id: str | None = None
    recommended_subcategory: str | None = None
    recommended_department_id: UUID | None = None
    recommended_department_code: str | None = None
    recommended_jurisdiction_id: UUID | None = None
    recommended_jurisdiction_code: str | None = None
    recommended_priority: PriorityLevel | None = None
    confidence: float | None = None
    confidence_band: Literal["high", "medium", "low"] | None = None
    rationale: str = ""
    uncertainty_reasons: list[str] = Field(default_factory=list)
    missing_details: list[str] = Field(default_factory=list)
    validation_outcome: ValidationOutcome
    validation_errors: list[str] = Field(default_factory=list)
    requires_human_review: bool
    review_reasons: list[str] = Field(default_factory=list)
    dispatch_status: DispatchStatus
    target_department_agent_id: UUID | None = None
    target_agent_revision_id: UUID | None = None
    dispatched_work_item_id: UUID | None = None
    human_review_status: HumanReviewStatus
    reviewed_by_user_id: UUID | None = None
    reviewed_at: datetime | None = None
    review_note: str | None = None
    error_code: str | None = None
    error_detail: str | None = None
    created_at: datetime
    updated_at: datetime


class DepartmentWorkItemRecord(BaseModel):
    model_config = ConfigDict(extra="forbid")

    id: UUID
    grievance_id: UUID
    triage_run_id: UUID | None = None
    department_id: UUID
    department_agent_id: UUID | None = None
    pinned_revision_id: UUID | None = None
    workflow_run_id: UUID
    workflow_job_id: UUID | None = None
    jurisdiction_id: UUID | None = None
    priority: PriorityLevel
    status: Literal[
        "QUEUED_FOR_EMPLOYEE",
        "ACKNOWLEDGED_BY_STAFF",
        "HANDLED",
        "BLOCKED_EMPLOYEE_UNAVAILABLE",
        "RUNNING",
        "WAITING_FOR_REVIEW",
        "COMPLETED",
        "FAILED",
    ]
    blocked_reason: str | None = None
    safe_summary: str = ""
    created_at: datetime
    updated_at: datetime


class TriageExecutionEventSummary(BaseModel):
    model_config = ConfigDict(extra="forbid")

    seq_id: int
    event_type: str
    actor_kind: str
    occurred_at: datetime
    workflow_run_id: UUID | None = None
    grievance_id: UUID | None = None
    correlation_id: UUID | None = None
    safe_payload: dict[str, object] = Field(default_factory=dict)


class StaffTriageQueueResponse(BaseModel):
    model_config = ConfigDict(extra="forbid")

    items: list[GrievanceTriageRunRecord]
    work_items: list[DepartmentWorkItemRecord] = Field(default_factory=list)
    catalogue: ClassificationCatalogue


class StaffTriageDetailResponse(BaseModel):
    model_config = ConfigDict(extra="forbid")

    triage_run: GrievanceTriageRunRecord | None = None
    work_item: DepartmentWorkItemRecord | None = None
    execution_events: list[TriageExecutionEventSummary] = Field(default_factory=list)
    catalogue: ClassificationCatalogue


class TriggerClassificationRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")

    idempotency_key: str | None = Field(default=None, max_length=120)
    force_reclassify: bool = False


class ConfirmOrCorrectRoutingRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")

    action: Literal["confirm", "correct"]
    category_id: str | None = Field(default=None, max_length=64)
    jurisdiction_id: UUID | None = None
    priority: PriorityLevel | None = None
    review_note: str = Field(..., min_length=3, max_length=500)
    expected_version: int | None = Field(default=None, ge=1)

    @field_validator("review_note")
    @classmethod
    def _clean_note(cls, v: str) -> str:
        cleaned = " ".join(v.split()).strip()
        if len(cleaned) < 3:
            raise ValueError("review_note must contain at least 3 non-whitespace characters.")
        return cleaned


class ConfirmOrCorrectRoutingResponse(BaseModel):
    model_config = ConfigDict(extra="forbid")

    grievance_id: UUID
    tracking_ref: str
    category_id: str
    department_id: UUID
    jurisdiction_id: UUID | None = None
    priority: PriorityLevel
    is_sensitive: bool
    identity_hiding: bool
    status: str
    version: int
    dispatch_status: DispatchStatus
    work_item_id: UUID | None = None
