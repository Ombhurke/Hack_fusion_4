"""Additive O3 status-transition adapter bridging A08 canonical decision commits."""

from __future__ import annotations

import uuid
from dataclasses import dataclass
from typing import Any, Literal

from psycopg import Connection

from app.features.status_transitions.schemas import CanonicalStatus, TransitionRequest
from app.features.status_transitions.service import (
    _StaffAssignmentRow,
    apply_status_transition_in_tx,
)
from app.features.v4_decisions import DecisionCommitResult, DecisionPreviewResult


@dataclass(frozen=True)
class V4DecisionTransitionPlan:
    """Mapped O3 transition payload derived from a v4 decision preview or commit."""

    target_status: CanonicalStatus
    reason_code: str
    safe_note: str
    resolution_attempt_id: uuid.UUID | None = None


def map_preview_to_transition_plan(preview: DecisionPreviewResult) -> V4DecisionTransitionPlan:
    """Translate an A08 decision preview into the canonical O3 transition target."""
    if preview.recommended_status == "RESOLVED":
        return V4DecisionTransitionPlan(
            target_status="RESOLVED",
            reason_code=f"V4_{preview.controlling_rule_id}_READY",
            safe_note=(
                f"v4 decision ready under {preview.controlling_rule_id} (epoch {preview.epoch})"
            ),
        )
    if preview.recommended_status == "NEEDS_REVIEW":
        return V4DecisionTransitionPlan(
            target_status="RESOLUTION_PENDING_REVIEW",
            reason_code=f"V4_{preview.controlling_rule_id}_REVIEW",
            safe_note=f"Held for independent review under {preview.controlling_rule_id}",
        )
    return V4DecisionTransitionPlan(
        target_status="IN_PROGRESS",
        reason_code=f"V4_{preview.controlling_rule_id}_HELD",
        safe_note=f"Blocked from resolution under {preview.controlling_rule_id}",
    )


def map_commit_to_transition_request(commit: DecisionCommitResult) -> TransitionRequest:
    """Build a canonical O3 TransitionRequest carrying A08 rule & timeout provenance."""
    attempt_uuid = uuid.uuid5(uuid.NAMESPACE_URL, commit.resolution_identity_id)
    timeout_suffix = (
        f"; retained_timeout={commit.retained_timeout_receipt}"
        if commit.retained_timeout_receipt
        else ""
    )
    note = (
        f"v4 commit {commit.commit_id} rule={commit.controlling_rule_id} "
        f"epoch={commit.epoch} res_id={commit.resolution_identity_id}{timeout_suffix}"
    )[:500]
    return TransitionRequest(
        to_status="RESOLVED",
        reason_code=f"V4_{commit.controlling_rule_id}_RESOLVED",
        safe_note=note,
        resolution_attempt_id=attempt_uuid,
    )


class V4DecisionTransitionAdapter:
    """Applies committed A08 decisions onto legacy O3 grievance status rows safely."""

    def apply_decision_commit_in_tx(
        self,
        conn: Connection[Any],
        *,
        grievance_id: uuid.UUID,
        commit: DecisionCommitResult,
        actor_user_id: uuid.UUID,
        actor_role: Literal["officer", "supervisor", "admin"] = "officer",
        actor_assignments: list[_StaffAssignmentRow] | None = None,
    ) -> uuid.UUID:
        """Persist a committed v4 RESOLVED outcome via O3's canonical transition engine."""
        actor_kind: Literal["officer", "supervisor", "system"] = (
            "system"
            if commit.actor_kind == "AI_SYSTEM"
            else ("supervisor" if actor_role in {"supervisor", "admin"} else "officer")
        )
        payload = map_commit_to_transition_request(commit)
        result = apply_status_transition_in_tx(
            conn,
            grievance_lookup_sql="g.id = %s",
            grievance_lookup_val=grievance_id,
            actor_user_id=actor_user_id,
            actor_role=actor_role,
            actor_kind=actor_kind,
            actor_assignments=actor_assignments,
            payload=payload,
        )
        return result.status_history_id
