"""Canonical officer-facing AI work status mapping (single source of truth).

Maps internal `department_ai_work_items.status` and approval state into the exact
7 plain-language statuses answering: who is doing what, and whether a human must act.
Never conflates AI completion with grievance resolution.
"""

from __future__ import annotations

from dataclasses import dataclass
from typing import Literal

OfficerAiStatusLabel = Literal[
    "Queued",
    "Investigating",
    "Waiting for officer",
    "Waiting for supervisor approval",
    "AI work complete",
    "Blocked",
    "Failed",
]


@dataclass(frozen=True)
class OfficerAiStatusSummary:
    label: OfficerAiStatusLabel
    human_action_needed: bool
    actor_hint: str


def derive_officer_ai_status(
    work_item_status: str | None,
    *,
    has_pending_approval: bool = False,
    grievance_status: str | None = None,
) -> OfficerAiStatusSummary:
    """Return the exact officer-facing AI status label and human-action requirement."""
    if has_pending_approval:
        return OfficerAiStatusSummary(
            label="Waiting for supervisor approval",
            human_action_needed=True,
            actor_hint="Supervisor decision required before the AI action can proceed",
        )
    key = (work_item_status or "").strip().upper()
    if key == "QUEUED_FOR_EMPLOYEE":
        return OfficerAiStatusSummary(
            label="Queued",
            human_action_needed=False,
            actor_hint="Waiting for department AI worker slot",
        )
    if key == "RUNNING":
        return OfficerAiStatusSummary(
            label="Investigating",
            human_action_needed=False,
            actor_hint="Department AI employee is investigating this case",
        )
    if key in {"WAITING_FOR_REVIEW", "ACKNOWLEDGED_BY_STAFF"}:
        return OfficerAiStatusSummary(
            label="Waiting for officer",
            human_action_needed=True,
            actor_hint="Officer review or follow-up action needed",
        )
    if key in {"COMPLETED", "HANDLED"}:
        resolved = (grievance_status or "").strip().upper() in {"RESOLVED", "CLOSED"}
        return OfficerAiStatusSummary(
            label="AI work complete",
            human_action_needed=not resolved,
            actor_hint=(
                "AI briefing complete and grievance is resolved"
                if resolved
                else "AI briefing complete — awaiting officer resolution"
            ),
        )
    if key == "BLOCKED_EMPLOYEE_UNAVAILABLE":
        return OfficerAiStatusSummary(
            label="Blocked",
            human_action_needed=True,
            actor_hint="Department AI employee is paused, unpublished, missing, or out of scope",
        )
    if key == "FAILED":
        return OfficerAiStatusSummary(
            label="Failed",
            human_action_needed=True,
            actor_hint="AI execution failed; manual handling remains available",
        )
    return OfficerAiStatusSummary(
        label="Queued",
        human_action_needed=False,
        actor_hint="Awaiting AI status update",
    )
