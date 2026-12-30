"""Proposed shared operational ownership & pre-dispatch fence contracts (Dev B).

NOTE: Proposal module only — NOT a frozen team-wide contract until Dev A and Dev C review.
Preserves official dataset values (including `before_after` and `officer_note` in `evidence_mode`),
keeps incident membership owned by Dev A and physical work-order authority owned by Dev B,
and never infers links from UUID shape, tracking references, or shared phone/email addresses.
"""

from __future__ import annotations

import uuid
from dataclasses import dataclass, field
from datetime import datetime
from typing import Literal

# Preserves official HackFusion dataset evidence modes (never impose an incompatible enum).
OfficialEvidenceMode = Literal[
    "none",
    "photo",
    "document",
    "paired_photo_and_document",
    "inspection_record",
    "before_after",
    "officer_note",
]

DispatchOriginKind = Literal[
    "contractor_assignment",
    "v4_work_order_task",
    "citizen_verification",
    "grievance_notification",
    "unverified_legacy",
]

IncidentMatchDecision = Literal[
    "CONFIRMED_SHARED_DEFECT",
    "AMBIGUOUS_REVIEW",
    "DEPENDENCY_LINK",
    "SEPARATE",
]

ReceiptDeliveryStatus = Literal[
    "QUEUED",
    "SENT",
    "DELIVERED",
    "READ",
    "FAILED",
    "UNKNOWN_PENDING_RECONCILE",
    "SUPPRESSED",
    "MOCK_DELIVERED",
]


@dataclass(frozen=True)
class EffectivePolicyDecision:
    """Read-only fixture-compatible policy decision produced by Dev A."""

    policy_snapshot_id: str
    policy_version: str
    category_id: str
    department_id: uuid.UUID
    department_code: str
    taluka_code: str
    effective_sla_days: int
    evidence_mode: str  # Official dataset values incl. "before_after", "officer_note"
    is_sensitive: bool
    identity_hiding: bool
    auto_resolution_allowed: bool
    requires_human_review: bool
    outcome: Literal["AUTHORIZED", "NEEDS_CLARIFICATION", "OUT_OF_SCOPE_REFERRAL", "DENIED"]
    mock_webhook_id: str | None = None
    reason_code: str = ""


@dataclass(frozen=True)
class IncidentSnapshot:
    """Read-only fixture-compatible incident membership snapshot produced by Dev A."""

    incident_id: str
    incident_version: int
    root_case_ref: str
    department_code: str
    category_id: str
    match_decision: IncidentMatchDecision
    member_case_refs: tuple[str, ...] = ()
    active_work_order_id: uuid.UUID | None = None
    policy_version: str = ""
    sensitive_redacted: bool = False


@dataclass(frozen=True)
class CaseWorkOrderBinding:
    """Explicit, version-fenced case/incident -> V4 task -> Group 4 order -> Group 3 assignment link."""

    grievance_id: uuid.UUID
    case_ref: str
    v4_thread_id: uuid.UUID | None
    v4_task_id: str | None
    work_order_id: uuid.UUID | None
    contractor_assignment_id: uuid.UUID | None
    case_version: int
    workflow_epoch: int
    order_version: int | None
    policy_version: str
    incident_id: str | None = None
    is_incident_root: bool = False
    origin_kind: DispatchOriginKind = "unverified_legacy"
    idempotency_key: str = ""


@dataclass(frozen=True)
class ConfirmationWaiverRecord:
    """Explicit record for policy-authorized waiver (NEVER sets ACCEPTED / accepted_at / confirmed_at)."""

    waiver_reason: str
    waiver_actor_id: uuid.UUID
    waiver_at: datetime
    contractor_acknowledged: Literal[False] = False


@dataclass(frozen=True)
class CommunicationCommand:
    """Unified authorized communication intent across Gmail, Meta WhatsApp, Voice, and Lab Mock."""

    command_id: str
    case_ref: str
    grievance_id: uuid.UUID
    origin_kind: DispatchOriginKind
    channel: Literal["email", "whatsapp", "voice", "mock"]
    purpose: Literal[
        "work_order_dispatch",
        "followup",
        "clarification",
        "verification_request",
        "status_update",
    ]
    recipient_scope: Literal["contractor", "citizen", "officer"]
    recipient_ref: str
    case_version: int
    workflow_epoch: int
    policy_version: str
    order_version: int | None = None
    incident_id: str | None = None
    work_order_id: uuid.UUID | None = None
    contractor_assignment_id: uuid.UUID | None = None
    objective_id: str | None = None
    consent_confirmed: bool = False
    approved_by_user_id: uuid.UUID | None = None
    requires_officer_approval: bool = True
    lab_mock_only: bool = False
    mock_webhook_id: str | None = None
    metadata: dict[str, str] = field(default_factory=dict)


@dataclass(frozen=True)
class CommunicationReceipt:
    """Transport receipt — NEVER certifies repair proof or contractor acceptance."""

    receipt_id: str
    command_id: str
    channel: Literal["email", "whatsapp", "voice", "mock"]
    provider: Literal["gmail", "meta_cloud", "twilio", "elevenlabs", "lab_mock"]
    provider_message_or_call_id: str | None
    delivery_status: ReceiptDeliveryStatus
    origin_kind: DispatchOriginKind
    error_code: str | None = None
    proof_verified: Literal[False] = False
    contractor_accepted: Literal[False] = False


@dataclass(frozen=True)
class FenceCheckResult:
    allowed: bool
    reason_code: str
    detail: str


def resolve_intervention_scope_key(
    *,
    grievance_id: uuid.UUID,
    incident: IncidentSnapshot | None,
) -> str:
    """Return the unique active physical-intervention key.

    Confirmed shared defects share ONE physical work order key (`incident:<id>`);
    ambiguous, dependency-linked, or separate cases stay strictly independent (`case:<uuid>`).
    """
    if incident is not None and incident.match_decision == "CONFIRMED_SHARED_DEFECT":
        clean_inc = incident.incident_id.strip()
        if clean_inc:
            return f"incident:{clean_inc}"
    return f"case:{grievance_id}"


def evaluate_pre_dispatch_fences(
    command: CommunicationCommand,
    *,
    current_case_version: int,
    current_workflow_epoch: int,
    current_policy_version: str,
    current_order_version: int | None,
    recipient_verified: bool,
) -> FenceCheckResult:
    """Deterministic pre-dispatch fence check enforced immediately before any external send/call."""
    if not command.command_id.strip():
        return FenceCheckResult(False, "MISSING_IDEMPOTENCY_KEY", "command_id is required.")
    if command.case_version != current_case_version:
        return FenceCheckResult(
            False,
            "STALE_CASE_VERSION",
            f"Command case_version {command.case_version} != current {current_case_version}.",
        )
    if command.workflow_epoch != current_workflow_epoch:
        return FenceCheckResult(
            False,
            "STALE_WORKFLOW_EPOCH",
            f"Command epoch {command.workflow_epoch} != current {current_workflow_epoch}.",
        )
    if command.policy_version != current_policy_version:
        return FenceCheckResult(
            False,
            "STALE_POLICY_VERSION",
            f"Command policy_version {command.policy_version!r} != current {current_policy_version!r}.",
        )
    if command.order_version is not None and current_order_version is not None:
        if command.order_version != current_order_version:
            return FenceCheckResult(
                False,
                "STALE_ORDER_VERSION",
                f"Command order_version {command.order_version} != current {current_order_version}.",
            )
    if command.origin_kind == "unverified_legacy":
        return FenceCheckResult(
            False,
            "AMBIGUOUS_DISPATCH_ORIGIN",
            "Refusing dispatch with unverified_legacy origin.",
        )
    if command.origin_kind == "contractor_assignment":
        if command.contractor_assignment_id is None:
            return FenceCheckResult(
                False,
                "MISSING_ASSIGNMENT_ID",
                "contractor_assignment origin requires explicit contractor_assignment_id.",
            )
        if command.contractor_assignment_id == command.grievance_id:
            return FenceCheckResult(
                False,
                "INVALID_ASSIGNMENT_EQUALS_GRIEVANCE",
                "contractor_assignment_id must not equal grievance_id.",
            )
    if command.lab_mock_only:
        if command.channel != "mock" or not (command.mock_webhook_id or "").strip():
            return FenceCheckResult(
                False,
                "LAB_MOCK_ONLY_POLICY",
                "Official lab policy allows authorized synthetic mock_webhook_id only.",
            )
        return FenceCheckResult(True, "AUTHORIZED_LAB_MOCK", "Lab mock dispatch authorized.")
    if not recipient_verified:
        return FenceCheckResult(
            False,
            "RECIPIENT_NOT_VERIFIED",
            "Target recipient identity is not verified in the authorized directory.",
        )
    if command.channel in {"whatsapp", "voice"} and not command.consent_confirmed:
        return FenceCheckResult(
            False,
            "CONSENT_REQUIRED",
            f"Explicit {command.channel} consent is required (never inferred across channels).",
        )
    if command.requires_officer_approval and command.approved_by_user_id is None:
        return FenceCheckResult(
            False,
            "APPROVAL_REQUIRED",
            "Explicit officer/admin approval is required before dispatch.",
        )
    return FenceCheckResult(True, "AUTHORIZED", "All pre-dispatch fences passed.")


def build_lab_mock_receipt(command: CommunicationCommand) -> CommunicationReceipt:
    """Create an authorized synthetic lab receipt without contacting any external endpoint."""
    if not command.lab_mock_only or not (command.mock_webhook_id or "").strip():
        raise ValueError("build_lab_mock_receipt requires lab_mock_only=True and mock_webhook_id.")
    return CommunicationReceipt(
        receipt_id=f"mockrcpt_{command.command_id[:24]}",
        command_id=command.command_id,
        channel="mock",
        provider="lab_mock",
        provider_message_or_call_id=command.mock_webhook_id,
        delivery_status="MOCK_DELIVERED",
        origin_kind=command.origin_kind,
        proof_verified=False,
        contractor_accepted=False,
    )
