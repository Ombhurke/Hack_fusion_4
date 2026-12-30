"""Deterministic Phase 4 policy gate, action digest verification, and repository protocol."""

from __future__ import annotations

import hashlib
import json
from dataclasses import dataclass
from typing import Any, Literal, Protocol
from uuid import UUID

from pydantic import BaseModel, ConfigDict, Field

from app.features.ai_case.guardrails import redact_secrets
from app.features.department_ai.agent_runtime import DurableCheckpointStore
from app.features.department_ai.classification_schemas import TriageExecutionEventSummary
from app.features.department_ai.model_client import ToolSchemaSpec
from app.features.department_ai.phase4_schemas import (
    AiActionApprovalRecord,
    AiTaskAssignmentRecord,
    ApprovalActionType,
    ApprovalDecisionRequest,
    DepartmentWorkExecutionRecord,
    StaffSupervisorOverviewResponse,
)
from app.features.department_ai.tools import PinnedToolExecutionContext
from app.features.status_transitions.schemas import ALLOWED_TRANSITIONS

# Operational / propose tools added in Phase 4 alongside Phase 2 read tools.
PHASE4_OPERATIONAL_TOOLS = frozenset(
    {
        "status.propose",
        "assignment.propose",
        "copilot_draft_reply",
        "verify_resolution",
        "communication.propose",
    }
)


# Owner decision, 30 Dec 2026. A changed case or new evidence still invalidates a request earlier.
APPROVAL_TTL_MINUTES = 36 * 60


class ProposeStatusArgs(BaseModel):
    model_config = ConfigDict(extra="forbid")

    ref_or_id: str = Field(min_length=2, max_length=128)
    to_status: str = Field(min_length=2, max_length=64)
    rationale: str = Field(min_length=5, max_length=500)


class ProposeAssignmentArgs(BaseModel):
    model_config = ConfigDict(extra="forbid")

    ref_or_id: str = Field(min_length=2, max_length=128)
    target_officer_id: UUID | None = None
    rationale: str = Field(min_length=5, max_length=500)


class DraftReplyArgs(BaseModel):
    model_config = ConfigDict(extra="forbid")

    ref_or_id: str = Field(min_length=2, max_length=128)
    message_text: str = Field(min_length=5, max_length=2000)
    rationale: str = Field(min_length=3, max_length=500)


class SendEmailArgs(BaseModel):
    model_config = ConfigDict(extra="forbid")

    ref_or_id: str = Field(min_length=2, max_length=128)
    recipient_email: str = Field(min_length=5, max_length=320)
    subject: str = Field(min_length=2, max_length=240)
    body_text: str = Field(min_length=5, max_length=4000)
    rationale: str = Field(min_length=3, max_length=500)


class VerifyResolutionArgs(BaseModel):
    model_config = ConfigDict(extra="forbid")

    ref_or_id: str = Field(min_length=2, max_length=128)
    resolution_summary: str = Field(min_length=5, max_length=1000)
    ready_to_close: bool = True


class DelegateTaskArgs(BaseModel):
    model_config = ConfigDict(extra="forbid")

    grievance_ref_or_id: str = Field(min_length=2, max_length=128)
    target_department_code: str = Field(min_length=2, max_length=64)
    brief: str = Field(min_length=5, max_length=2000)
    mode: Literal["work", "consult"] = "work"


class ProposeCommunicationArgs(BaseModel):
    model_config = ConfigDict(extra="forbid")

    ref_or_id: str = Field(min_length=2, max_length=128)
    contact_id: str | None = Field(default=None, max_length=128)
    requested_channels: list[Literal["email", "whatsapp", "voice"]] = Field(
        default_factory=lambda: ["whatsapp"], min_length=1, max_length=3
    )
    subject: str = Field(min_length=3, max_length=220)
    body_text: str = Field(min_length=5, max_length=4000)
    voice_objective: Literal["clarification", "resolution_verification", "contractor_followup"] | None = None
    voice_cycle_id: str | None = Field(default=None, max_length=128)
    work_order_task_id: str | None = Field(default=None, max_length=128)
    rationale: str = Field(min_length=3, max_length=500)


PHASE4_TOOL_SCHEMAS: dict[str, ToolSchemaSpec] = {
    "status.propose": ToolSchemaSpec(
        name="status.propose",
        description=(
            "Propose a canonical grievance status transition using ONLY valid statuses "
            "(SUBMITTED, TRIAGE_PENDING, NEEDS_CLARIFICATION, ASSIGNED, IN_PROGRESS, "
            "RESOLUTION_PENDING_REVIEW, RESOLVED, REOPENED, CLOSED — never TRIAGED or "
            "REJECTED). From TRIAGE_PENDING only NEEDS_CLARIFICATION or ASSIGNED are allowed. "
            "Never auto-closes sensitive cases."
        ),
        parameters_schema=ProposeStatusArgs.model_json_schema(),
    ),
    "assignment.propose": ToolSchemaSpec(
        name="assignment.propose",
        description="Propose assigning the grievance to an authorized officer for human sign-off.",
        parameters_schema=ProposeAssignmentArgs.model_json_schema(),
    ),
    "copilot_draft_reply": ToolSchemaSpec(
        name="copilot_draft_reply",
        description=(
            "Draft an official citizen-facing response update for human officer approval."
        ),
        parameters_schema=DraftReplyArgs.model_json_schema(),
    ),
    "verify_resolution": ToolSchemaSpec(
        name="verify_resolution",
        description="Submit resolution verification proposal for human officer review.",
        parameters_schema=VerifyResolutionArgs.model_json_schema(),
    ),
    "email_send": ToolSchemaSpec(
        name="email_send",
        description=(
            "Draft an outbound reply via the department's authorized mailbox for "
            "human officer review before sending."
        ),
        parameters_schema=SendEmailArgs.model_json_schema(),
    ),
    "communication.propose": ToolSchemaSpec(
        name="communication.propose",
        description=(
            "Propose one pinned, auditable email, WhatsApp-only, dual-channel, or voice "
            "communication bound to case version, epoch, policy version, and approved directory "
            "contact for mandatory human officer approval (never dispatches directly)."
        ),
        parameters_schema=ProposeCommunicationArgs.model_json_schema(),
    ),
}


def compute_action_digest(
    *,
    action_type: ApprovalActionType,
    target_id: str,
    action_payload: dict[str, Any],
    department_id: UUID,
) -> str:
    """Compute a deterministic SHA-256 digest binding the exact approved action & target scope."""
    canonical = json.dumps(
        {
            "action_type": action_type,
            "target_id": target_id,
            "department_id": str(department_id),
            "action_payload": action_payload,
        },
        sort_keys=True,
        separators=(",", ":"),
        default=str,
    ).encode("utf-8")
    return hashlib.sha256(canonical).hexdigest()


@dataclass(frozen=True)
class ActionPolicyDecision:
    permitted: bool
    requires_human_approval: bool
    action_type: ApprovalActionType | None = None
    error_code: str | None = None
    reason: str = ""


def evaluate_propose_action_policy(
    *,
    tool_name: str,
    tool_grant_mode: str | None,
    args: dict[str, Any],
    grievance_status: str,
    is_sensitive: bool,
    identity_hiding: bool,
    auto_resolution_allowed: bool,
    escalation_policy: dict[str, Any],
) -> ActionPolicyDecision:
    """Enforce mandatory policy, sensitive-case rules, and approval gates deterministically."""
    if tool_grant_mode is None or tool_grant_mode == "deny":
        return ActionPolicyDecision(
            permitted=False,
            requires_human_approval=False,
            error_code="TOOL_GRANT_DENIED",
            reason=f"Tool '{tool_name}' is not granted in published employee configuration.",
        )

    require_for = set(escalation_policy.get("require_human_approval_for") or [])
    approval_mode = str(escalation_policy.get("approval_mode", "strict_human_approval"))

    if tool_name == "status.propose":
        to_status = str(args.get("to_status", "")).strip().upper()
        if to_status == "REJECTED":
            return ActionPolicyDecision(
                permitted=False,
                requires_human_approval=False,
                error_code="AUTO_REJECT_FORBIDDEN",
                reason="Mandatory policy prohibits AI-initiated rejection of grievances.",
            )
        if (is_sensitive or identity_hiding) and to_status in {"RESOLVED", "CLOSED"}:
            return ActionPolicyDecision(
                permitted=False,
                requires_human_approval=False,
                error_code="SENSITIVE_AUTO_CLOSE_FORBIDDEN",
                reason=(
                    "Mandatory policy prohibits AI employees from automatically "
                    "closing or resolving sensitive/identity-hiding grievances."
                ),
            )
        allowed_next = ALLOWED_TRANSITIONS.get(grievance_status, ())
        if to_status not in allowed_next:
            return ActionPolicyDecision(
                permitted=False,
                requires_human_approval=False,
                error_code="INVALID_STATUS_TRANSITION",
                reason=(f"Cannot transition grievance from '{grievance_status}' to '{to_status}'."),
            )
        if to_status in {"RESOLVED", "CLOSED"} and not auto_resolution_allowed:
            return ActionPolicyDecision(
                permitted=True,
                requires_human_approval=True,
                action_type="PROPOSE_STATUS_TRANSITION",
                reason="Category policy requires human officer sign-off before closure.",
            )
        needs_gate = (
            tool_grant_mode == "require_approval"
            or "status.propose" in require_for
            or approval_mode == "strict_human_approval"
            or to_status in {"RESOLVED", "CLOSED", "NEEDS_CLARIFICATION"}
            or is_sensitive
        )
        return ActionPolicyDecision(
            permitted=True,
            requires_human_approval=needs_gate,
            action_type="PROPOSE_STATUS_TRANSITION",
            reason="Status transition proposal queued for human officer review.",
        )

    if tool_name == "assignment.propose":
        needs_gate = (
            tool_grant_mode == "require_approval"
            or "assignment.propose" in require_for
            or approval_mode == "strict_human_approval"
            or is_sensitive
        )
        return ActionPolicyDecision(
            permitted=True,
            requires_human_approval=needs_gate,
            action_type="PROPOSE_ASSIGNMENT",
            reason="Officer assignment proposal queued for human review.",
        )

    if tool_name == "copilot_draft_reply":
        return ActionPolicyDecision(
            permitted=True,
            requires_human_approval=True,
            action_type="DRAFT_CITIZEN_REPLY",
            reason="Citizen-facing communication always requires human approval.",
        )

    if tool_name == "verify_resolution":
        if is_sensitive or identity_hiding:
            return ActionPolicyDecision(
                permitted=False,
                requires_human_approval=False,
                error_code="SENSITIVE_AUTO_CLOSE_FORBIDDEN",
                reason="Sensitive grievances require direct human closure review.",
            )
        return ActionPolicyDecision(
            permitted=True,
            requires_human_approval=True,
            action_type="VERIFY_RESOLUTION",
            reason="Resolution verification requires human officer sign-off.",
        )

    if tool_name == "communication.propose":
        from app.features.ai_case.guardrails import inspect_untrusted_text

        subj = str(args.get("subject") or "")
        body = str(args.get("body_text") or "")
        guard = inspect_untrusted_text(f"{subj}\n{body}")
        if not guard.allowed:
            return ActionPolicyDecision(
                permitted=False,
                requires_human_approval=False,
                error_code="PROMPT_INJECTION_BLOCKED",
                reason="Communication proposal blocked by untrusted-instruction safety check.",
            )
        channels = [str(c).strip().lower() for c in (args.get("requested_channels") or [])]
        if not channels or any(c not in {"email", "whatsapp", "voice"} for c in channels):
            return ActionPolicyDecision(
                permitted=False,
                requires_human_approval=False,
                error_code="INVALID_CHANNEL",
                reason="requested_channels must contain only email, whatsapp, or voice.",
            )
        if "voice" in channels:
            v_obj = args.get("voice_objective")
            if v_obj not in {"clarification", "resolution_verification", "contractor_followup"}:
                return ActionPolicyDecision(
                    permitted=False,
                    requires_human_approval=False,
                    error_code="MISSING_VOICE_OBJECTIVE",
                    reason="Voice proposals require a validated objective.",
                )
            if v_obj == "resolution_verification" and not str(args.get("voice_cycle_id") or "").strip():
                return ActionPolicyDecision(
                    permitted=False,
                    requires_human_approval=False,
                    error_code="MISSING_VERIFICATION_CYCLE",
                    reason="Resolution verification voice proposals require an active cycle_id.",
                )
        return ActionPolicyDecision(
            permitted=True,
            requires_human_approval=True,
            action_type="PROPOSE_COMMUNICATION",
            reason=(
                "Unified communication proposal queued for mandatory officer review "
                "before any external dispatch."
            ),
        )

    if tool_name == "email_send":
        return ActionPolicyDecision(
            permitted=False,
            requires_human_approval=False,
            error_code="EMAIL_SEND_DISABLED",
            reason=(
                "AI employees have read-only email access; sending or replying to emails is "
                "not allowed."
            ),
        )

    return ActionPolicyDecision(
        permitted=False,
        requires_human_approval=False,
        error_code="UNSUPPORTED_OPERATIONAL_TOOL",
        reason=f"Tool '{tool_name}' is not supported as a Phase 4 action.",
    )


def sanitize_action_payload(payload: dict[str, Any]) -> dict[str, Any]:
    cleaned: dict[str, Any] = {}
    for k, v in payload.items():
        if isinstance(v, str):
            cleaned[k] = redact_secrets(v)[:1000]
        else:
            cleaned[k] = v
    return cleaned


@dataclass(frozen=True)
class ClaimedWorkItemExecution:
    claimed: bool
    block_reason: str | None
    work_item: DepartmentWorkExecutionRecord
    grievance_id: UUID
    grievance_version: int
    grievance_status: str
    is_sensitive: bool
    identity_hiding: bool
    auto_resolution_allowed: bool
    department_id: UUID
    source_department_id: str
    employee_run_id: UUID | None
    department_agent_id: UUID | None
    published_revision_id: UUID | None
    published_revision_number: int | None
    workflow_run_id: UUID
    workflow_job_id: UUID | None
    correlation_id: UUID
    config_snapshot: dict[str, Any]
    tool_context: PinnedToolExecutionContext | None = None
    checkpoint_store: DurableCheckpointStore | None = None
    resume_from_checkpoint: bool = False


class Phase4Repository(Protocol):
    """Repository protocol for Phase 4 work execution, delegation trees, & human approvals."""

    def list_work_items(
        self, actor_user_id: UUID, *, department_id: UUID | None = None
    ) -> list[DepartmentWorkExecutionRecord]: ...

    def get_work_item_detail(
        self, actor_user_id: UUID, work_item_id: UUID
    ) -> DepartmentWorkExecutionRecord: ...

    def claim_work_item_execution(
        self,
        actor_user_id: UUID,
        work_item_id: UUID,
        *,
        idempotency_key: str,
        force_retry: bool = False,
        is_system_worker: bool = False,
    ) -> ClaimedWorkItemExecution: ...

    def finish_work_item_execution(
        self,
        actor_user_id: UUID,
        *,
        work_item_id: UUID,
        run_id: UUID,
        status: Literal["completed", "waiting_for_approval", "failed"],
        result_summary: str | None,
        error_code: str | None,
        error_detail: str | None,
        steps_used: int,
        tool_calls_used: int,
        elapsed_active_ms: int,
        duration_ms: int,
        tool_receipts: list[dict[str, Any]],
        checkpoint_state: dict[str, Any],
        is_system_worker: bool = False,
    ) -> DepartmentWorkExecutionRecord: ...

    def request_action_approval(
        self,
        actor_user_id: UUID,
        *,
        assignment_id: UUID | None,
        work_item_id: UUID | None,
        run_id: UUID | None,
        grievance_id: UUID,
        department_id: UUID,
        jurisdiction_id: UUID | None,
        requesting_agent_id: UUID | None,
        requesting_revision_id: UUID | None,
        tool_name: str,
        action_type: ApprovalActionType,
        target_id: str,
        action_payload: dict[str, Any],
        expected_case_version: int,
        scope_snapshot: dict[str, Any],
        rationale: str,
        execution_idempotency_key: str,
        ttl_minutes: int = APPROVAL_TTL_MINUTES,
        is_system_worker: bool = False,
    ) -> AiActionApprovalRecord: ...

    def list_approvals(
        self,
        actor_user_id: UUID,
        *,
        status_filter: str = "all",
        grievance_ref_or_id: str | None = None,
    ) -> list[AiActionApprovalRecord]: ...

    def get_approval(self, actor_user_id: UUID, approval_id: UUID) -> AiActionApprovalRecord: ...

    def decide_and_execute_approval(
        self,
        actor_user_id: UUID,
        approval_id: UUID,
        payload: ApprovalDecisionRequest,
    ) -> tuple[AiActionApprovalRecord, bool, DepartmentWorkExecutionRecord | None]: ...

    def create_supervisor_root_assignment(
        self,
        actor_user_id: UUID,
        *,
        grievance_ref_or_id: str,
        brief: str,
        idempotency_key: str,
        max_depth: int,
        max_children: int,
        timeout_seconds: int,
    ) -> AiTaskAssignmentRecord: ...

    def delegate_child_assignment(
        self,
        actor_user_id: UUID,
        *,
        parent_assignment_id: UUID,
        grievance_id: UUID,
        target_department_code: str,
        brief: str,
        mode: Literal["work", "consult"],
        idempotency_key: str,
    ) -> AiTaskAssignmentRecord: ...

    def ensure_delegated_work_item(
        self, actor_user_id: UUID, assignment_id: UUID
    ) -> DepartmentWorkExecutionRecord: ...

    def update_assignment_state(
        self,
        actor_user_id: UUID,
        assignment_id: UUID,
        *,
        status: str,
        outcome: str | None = None,
        outcome_detail: str | None = None,
        result_summary: str | None = None,
        employee_run_id: UUID | None = None,
        work_item_id: UUID | None = None,
    ) -> AiTaskAssignmentRecord: ...

    def list_assignments_for_actor(
        self,
        actor_user_id: UUID,
        *,
        root_id: UUID | None = None,
        grievance_ref_or_id: str | None = None,
    ) -> list[AiTaskAssignmentRecord]: ...

    def list_execution_events(
        self,
        actor_user_id: UUID,
        *,
        grievance_id: UUID | None = None,
        limit: int = 40,
    ) -> list[TriageExecutionEventSummary]: ...

    def get_staff_overview(
        self,
        actor_user_id: UUID,
        *,
        grievance_ref_or_id: str | None = None,
    ) -> StaffSupervisorOverviewResponse: ...
