"""B09b Versioned Four-Department Employee Policy Studio (G16)."""

from __future__ import annotations

import uuid
from collections.abc import Callable
from datetime import UTC, datetime
from typing import Literal

from pydantic import BaseModel, ConfigDict, Field

from contracts.v4 import ContractRejectionError

DeptCode = Literal["D001", "D002", "D003", "D005"]

COMPATIBLE_MODELS: tuple[str, ...] = (
    "gemini-3.5-flash-lite",
    "gemini-2.5-flash",
    "gemini-2.5-pro",
)

DEPARTMENT_PRESETS: dict[DeptCode, dict[str, object]] = {
    "D001": {
        "name": "Public Works Department",
        "rubric_version": "roads-rubric-v1.0.0",
        "photo_required": True,
        "consultation_days": 7,
        "max_tool_calls": 6,
    },
    "D002": {
        "name": "Water Supply Department",
        "rubric_version": "water-rubric-v1.0.0",
        "photo_required": False,
        "consultation_days": 7,
        "max_tool_calls": 6,
    },
    "D003": {
        "name": "Sanitation Department",
        "rubric_version": "sanitation-rubric-v1.0.0",
        "photo_required": True,
        "consultation_days": 7,
        "max_tool_calls": 6,
    },
    "D005": {
        "name": "Electricity Distribution Department",
        "rubric_version": "electricity-rubric-v1.0.0",
        "photo_required": True,
        "consultation_days": 7,
        "max_tool_calls": 6,
    },
}


class EmployeePolicyDraft(BaseModel):
    """Editable v4 policy draft for one of the four authorized pilot departments."""

    model_config = ConfigDict(extra="forbid")

    department_code: DeptCode
    employee_name: str = Field(min_length=3, max_length=120)
    model_name: str = Field(min_length=3, max_length=80)
    rubric_version: str = Field(min_length=3, max_length=64)
    photo_required: bool = True
    consultation_days: int = Field(default=7, ge=1, le=30)
    max_tool_calls: int = Field(default=6, ge=1, le=12)
    allowed_sources: list[str] = Field(default_factory=list)
    allowed_tools: list[str] = Field(default_factory=list)
    sensitive_auto_close: Literal[False] = False


class PublishedPolicyRevision(BaseModel):
    """Immutable published employee policy revision (in-flight runs pin to revision_id)."""

    model_config = ConfigDict(extra="forbid")

    revision_id: str
    version: int = Field(ge=1)
    department_code: DeptCode
    policy: EmployeePolicyDraft
    published_by: str
    published_at: datetime
    status: Literal["ACTIVE", "ROLLED_BACK", "SUPERSEDED"] = "ACTIVE"


class PolicyValidationReport(BaseModel):
    """Deterministic validation result before save/publish."""

    model_config = ConfigDict(extra="forbid")

    valid: bool
    errors: list[str] = Field(default_factory=list)
    warnings: list[str] = Field(default_factory=list)


class EmployeePolicyStudioService:
    """Validates, simulates, publishes, and rolls back 4-dept policy revisions."""

    def __init__(self, *, clock: Callable[[], datetime] | None = None) -> None:
        self._clock = clock or (lambda: datetime.now(UTC))
        self._revisions: dict[DeptCode, list[PublishedPolicyRevision]] = {
            code: [] for code in ("D001", "D002", "D003", "D005")
        }

    def get_preset(self, dept: DeptCode) -> EmployeePolicyDraft:
        p = DEPARTMENT_PRESETS[dept]
        return EmployeePolicyDraft(
            department_code=dept,
            employee_name=f"{p['name']} Coordinator",
            model_name=COMPATIBLE_MODELS[0],
            rubric_version=str(p["rubric_version"]),
            photo_required=bool(p["photo_required"]),
            consultation_days=int(p["consultation_days"]),  # type: ignore[arg-type]
            max_tool_calls=int(p["max_tool_calls"]),  # type: ignore[arg-type]
            allowed_sources=["department_sop", "case_history"],
            allowed_tools=["case.get", "knowledge.retrieve", "detect_related_incidents"],
        )

    def validate(self, draft: EmployeePolicyDraft) -> PolicyValidationReport:
        errors: list[str] = []
        warnings: list[str] = []
        if draft.model_name not in COMPATIBLE_MODELS:
            errors.append(
                f"Model {draft.model_name!r} is not in compatible list {list(COMPATIBLE_MODELS)}."
            )
        if not draft.employee_name.strip():
            errors.append("Employee name is required.")
        if draft.department_code == "D002" and draft.photo_required:
            warnings.append(
                "Water Supply (D002) recommends continuity logs without mandatory photo."
            )
        if not draft.allowed_tools:
            warnings.append("No tools granted; employee will operate in read-only advisory mode.")
        return PolicyValidationReport(valid=(len(errors) == 0), errors=errors, warnings=warnings)

    def simulate(self, draft: EmployeePolicyDraft) -> dict[str, object]:
        report = self.validate(draft)
        return {
            "simulated": True,
            "is_production_effect": False,
            "department_code": draft.department_code,
            "valid": report.valid,
            "errors": report.errors,
            "warnings": report.warnings,
            "effective_clocks": {
                "consultation_days": draft.consultation_days,
                "official_sla_independent": True,
            },
            "sensitive_auto_close_blocked": True,
        }

    def publish(
        self,
        draft: EmployeePolicyDraft,
        *,
        actor_id: str,
        actor_role: str,
    ) -> PublishedPolicyRevision:
        if actor_role not in {"platform_admin", "department_admin"}:
            raise ContractRejectionError(
                "POLICY_RESTRICTED",
                "Only platform or department administrators may publish policy revisions.",
            )
        report = self.validate(draft)
        if not report.valid:
            raise ContractRejectionError("POLICY_RESTRICTED", "; ".join(report.errors))
        revs = self._revisions[draft.department_code]
        for idx, r in enumerate(revs):
            if r.status == "ACTIVE":
                revs[idx] = r.model_copy(update={"status": "SUPERSEDED"})
        next_ver = len(revs) + 1
        pub = PublishedPolicyRevision(
            revision_id=f"pol_{draft.department_code}_v{next_ver}_{uuid.uuid4().hex[:8]}",
            version=next_ver,
            department_code=draft.department_code,
            policy=draft,
            published_by=actor_id,
            published_at=self._clock(),
            status="ACTIVE",
        )
        revs.append(pub)
        return pub

    def rollback(
        self,
        *,
        department_code: DeptCode,
        target_revision_id: str,
        actor_role: str,
    ) -> PublishedPolicyRevision:
        if actor_role not in {"platform_admin", "department_admin"}:
            raise ContractRejectionError(
                "POLICY_RESTRICTED",
                "Only administrators may roll back a published policy revision.",
            )
        revs = self._revisions[department_code]
        target = next((r for r in revs if r.revision_id == target_revision_id), None)
        if target is None:
            raise ContractRejectionError(
                "SCOPE_MISMATCH",
                f"Revision {target_revision_id} not found for {department_code}.",
            )
        for idx, r in enumerate(revs):
            if r.status == "ACTIVE":
                revs[idx] = r.model_copy(update={"status": "ROLLED_BACK"})
            elif r.revision_id == target_revision_id:
                revs[idx] = r.model_copy(update={"status": "ACTIVE"})
        return next(r for r in revs if r.revision_id == target_revision_id)

    def get_active(self, department_code: DeptCode) -> PublishedPolicyRevision | None:
        return next(
            (r for r in reversed(self._revisions[department_code]) if r.status == "ACTIVE"),
            None,
        )

    def list_revisions(self, department_code: DeptCode) -> list[PublishedPolicyRevision]:
        return list(self._revisions[department_code])

    def validate_draft(self, draft: EmployeePolicyDraft) -> PolicyValidationReport:
        return self.validate(draft)

    def simulate_draft(self, draft: EmployeePolicyDraft) -> dict[str, object]:
        return self.simulate(draft)

    def publish_revision(
        self,
        draft: EmployeePolicyDraft,
        *,
        actor_id: str,
        actor_role: str,
    ) -> PublishedPolicyRevision:
        return self.publish(draft, actor_id=actor_id, actor_role=actor_role)

    def rollback_revision(
        self,
        *,
        department_code: DeptCode,
        target_revision_id: str,
        actor_role: str,
    ) -> PublishedPolicyRevision:
        return self.rollback(
            department_code=department_code,
            target_revision_id=target_revision_id,
            actor_role=actor_role,
        )
