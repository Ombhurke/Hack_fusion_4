"""Scoped Departmental Agent Memory & Investigation Continuation (D1 Batch B, Parts 2 & 5).

Composes existing LokSuno sources (`historical_case_retrieval`, `knowledge_service`,
`checkpoint_store`) with strict trust/provenance separation, department isolation,
sensitivity filtering, case-version validity checks, and zero hidden reasoning storage.

Trust tiers (explicit, never collapsed):
- authoritative_policy: Government rules/SOPs from authorized reference catalog
- approved_instruction: Published department AI instructions / approved operational feedback
- verified_fact: Verified grievance/case state & persisted tool outcomes
- historical_example: Resolved historical cases (advisory only, NEVER policy)
- ai_interpretation: Model-generated summaries/plans (never trusted knowledge)
- unverified_feedback: Staff feedback pending review (never injected as trusted knowledge)
"""

from __future__ import annotations

import hashlib
from dataclasses import dataclass, field
from datetime import UTC, datetime
from typing import Literal

from app.features.ai_case.guardrails import redact_secrets

MemoryTrustTier = Literal[
    "authoritative_policy",
    "approved_instruction",
    "verified_fact",
    "historical_example",
    "ai_interpretation",
    "unverified_feedback",
]

MemoryCategory = Literal[
    "working_memory",
    "historical_reference",
    "department_knowledge",
    "approved_feedback",
    "pending_followup",
    "tool_outcome",
]

InvestigationWaitState = Literal[
    "waiting_for_citizen",
    "waiting_for_evidence",
    "waiting_for_officer",
    "waiting_for_supervisor",
    "waiting_for_department",
    "ready_to_continue",
    "failed",
    "completed",
]

ReassessmentTrigger = Literal[
    "new_evidence",
    "field_investigation_completed",
    "officer_update",
    "citizen_clarification",
    "approval_accepted",
    "approval_rejected",
    "department_response",
    "case_transfer",
    "sla_risk_change",
    "material_grievance_update",
    "new_related_incident",
    "provider_recovery",
]

_TRUSTED_FOR_PROMPT: frozenset[MemoryTrustTier] = frozenset(
    {
        "authoritative_policy",
        "approved_instruction",
        "verified_fact",
        "historical_example",
    }
)


@dataclass(frozen=True)
class MemoryRecord:
    memory_id: str
    category: MemoryCategory
    trust_tier: MemoryTrustTier
    department_id: str
    case_id: str | None
    case_version: int | None
    content: str
    source_ref: str
    is_sensitive: bool = False
    is_approved: bool = False
    created_at: str = field(default_factory=lambda: datetime.now(UTC).isoformat())
    retention_tag: str = "standard"

    @property
    def is_trusted_knowledge(self) -> bool:
        """Unverified feedback & AI interpretations are NEVER treated as trusted knowledge."""
        if self.trust_tier == "unverified_feedback":
            return False
        if self.trust_tier == "approved_instruction" and not self.is_approved:
            return False
        return self.trust_tier in _TRUSTED_FOR_PROMPT


@dataclass(frozen=True)
class MemoryQueryScope:
    department_id: str
    actor_role: Literal["officer", "supervisor", "admin", "system_worker"]
    case_id: str | None = None
    case_version: int | None = None
    include_sensitive: bool = False
    max_items: int = 12


class ScopedDepartmentMemoryStore:
    """In-memory scoped store composing provenance, isolation, and anti-poisoning rules."""

    def __init__(self) -> None:
        self._records: list[MemoryRecord] = []

    def add(self, record: MemoryRecord) -> MemoryRecord:
        sanitized_content = redact_secrets(record.content).strip()[:2000]
        rec = MemoryRecord(
            memory_id=record.memory_id,
            category=record.category,
            trust_tier=record.trust_tier,
            department_id=record.department_id.strip().upper(),
            case_id=record.case_id,
            case_version=record.case_version,
            content=sanitized_content,
            source_ref=record.source_ref,
            is_sensitive=record.is_sensitive,
            is_approved=record.is_approved,
            created_at=record.created_at,
            retention_tag=record.retention_tag,
        )
        self._records.append(rec)
        return rec

    def retrieve(
        self,
        scope: MemoryQueryScope,
        *,
        categories: set[MemoryCategory] | None = None,
        trusted_only: bool = True,
    ) -> list[MemoryRecord]:
        dept_norm = scope.department_id.strip().upper()
        results: list[MemoryRecord] = []
        for rec in reversed(self._records):
            if rec.department_id != dept_norm:
                continue
            if rec.is_sensitive and not scope.include_sensitive:
                continue
            if (
                scope.case_id is not None
                and rec.case_id is not None
                and rec.case_id != scope.case_id
            ):
                continue
            if categories is not None and rec.category not in categories:
                continue
            if trusted_only and not rec.is_trusted_knowledge:
                continue
            results.append(rec)
            if len(results) >= max(1, scope.max_items):
                break
        return results

    def promote_approved_feedback(
        self,
        *,
        memory_id: str,
        department_id: str,
        approver_role: str,
        source_ref: str,
    ) -> MemoryRecord | None:
        """Explicitly promote reviewed feedback to approved_instruction (supervisor/admin only)."""
        if approver_role not in {"supervisor", "admin"}:
            raise PermissionError("Only supervisor or admin may promote feedback to knowledge.")
        dept_norm = department_id.strip().upper()
        for rec in self._records:
            if rec.memory_id == memory_id and rec.department_id == dept_norm:
                promoted = MemoryRecord(
                    memory_id=f"promoted:{rec.memory_id}",
                    category="approved_feedback",
                    trust_tier="approved_instruction",
                    department_id=rec.department_id,
                    case_id=None,
                    case_version=None,
                    content=rec.content,
                    source_ref=source_ref,
                    is_sensitive=rec.is_sensitive,
                    is_approved=True,
                )
                self._records.append(promoted)
                return promoted
        return None


@dataclass(frozen=True)
class ContinuationDecision:
    should_continue: bool
    wait_state: InvestigationWaitState
    trigger: ReassessmentTrigger
    reuse_completed_tools: tuple[str, ...]
    invalidate_completed_tools: tuple[str, ...]
    next_revision: int
    reason: str
    checkpoint_digest: str


def evaluate_investigation_continuation(
    *,
    grievance_id: str,
    previous_version: int,
    current_version: int,
    previous_revision: int,
    trigger: ReassessmentTrigger,
    completed_tool_ids: tuple[str, ...] = (),
    consequential_tool_ids: tuple[str, ...] = (),
    provider_available: bool = True,
) -> ContinuationDecision:
    """Determine how a paused/long-running investigation continues without repeating writes.

    Never overwrites authoritative grievance status — returns agent-scoped continuation state.
    """
    version_changed = current_version > previous_version
    consequential_set = set(consequential_tool_ids)

    # Always preserve already-executed consequential actions to prevent duplicate writes.
    reusable = tuple(
        tid for tid in completed_tool_ids if tid in consequential_set or not version_changed
    )
    invalidated = (
        tuple(tid for tid in completed_tool_ids if tid not in consequential_set)
        if version_changed
        else ()
    )

    if not provider_available:
        wait_state: InvestigationWaitState = "failed"
        should_continue = False
        reason = "Model provider unavailable; checkpoint preserved for retry upon recovery."
    elif trigger in {"citizen_clarification"}:
        wait_state = "ready_to_continue"
        should_continue = True
        reason = "Citizen clarification received; resuming investigation with updated facts."
    elif trigger in {"new_evidence", "field_investigation_completed", "material_grievance_update"}:
        wait_state = "ready_to_continue"
        should_continue = True
        reason = f"Material update ({trigger}) received; re-evaluating read-only findings."
    elif trigger == "approval_accepted":
        wait_state = "ready_to_continue"
        should_continue = True
        reason = "Human approval accepted; resuming remaining investigation steps."
    elif trigger == "approval_rejected":
        wait_state = "waiting_for_officer"
        should_continue = True
        reason = "Approval rejected; replanning without re-proposing rejected action."
    elif trigger == "department_response":
        wait_state = "ready_to_continue"
        should_continue = True
        reason = "Partner department response arrived; consolidating updated findings."
    elif trigger == "provider_recovery":
        wait_state = "ready_to_continue"
        should_continue = True
        reason = "Provider recovered; resuming from persisted checkpoint."
    else:
        wait_state = "ready_to_continue"
        should_continue = True
        reason = f"Reassessment triggered by {trigger}."

    next_rev = previous_revision + (1 if (version_changed or should_continue) else 0)
    digest_raw = (
        f"{grievance_id}:v{current_version}:r{next_rev}:{trigger}:{','.join(sorted(reusable))}"
    )
    digest = hashlib.sha256(digest_raw.encode()).hexdigest()[:16]
    return ContinuationDecision(
        should_continue=should_continue,
        wait_state=wait_state,
        trigger=trigger,
        reuse_completed_tools=reusable,
        invalidate_completed_tools=invalidated,
        next_revision=max(1, next_rev),
        reason=reason,
        checkpoint_digest=digest,
    )
