"""The review packet of an escalation: what is known, what is disputed, who decides, by when."""

from __future__ import annotations

from collections.abc import Iterable
from datetime import datetime, timedelta
from typing import Any

from app.features.operations_intelligence.detection import Row, Snapshot, aware

FINAL_LEVEL = 2
DEFAULT_HOURS = {1: 24, 2: 12}


def choose_reviewer(
    candidates: list[Row], *, level: int, excluded: set[str]
) -> dict[str, str] | None:
    """An independent person for this level, or None when nobody is available.

    Level 1 is a colleague in the department. Level 2 is an administrator. Whoever raised or
    handles the case is excluded.
    """
    ranks = ("officer", "admin", "platform_admin") if level == 1 else ("admin", "platform_admin")
    for role in ranks:
        for person in candidates:
            if person["role"] == role and person["user_id"] not in excluded:
                return {"user_id": person["user_id"], "role": role}
    return None


def review_deadline(case: Row | None, *, level: int, now: datetime) -> datetime:
    column = "escalation_first_hours" if level == 1 else "escalation_final_hours"
    hours = (case or {}).get(column) or DEFAULT_HOURS[level]
    return now + timedelta(hours=int(hours))


_DISSENT = {
    "EVIDENCE_REJECTED": "Completion evidence was rejected",
    "contractor.assignment.declined": "A contractor declined the work",
    "community.dispute_opened": "The citizen disputed the resolution",
}


def dissent(events: Iterable[Any]) -> list[dict[str, str]]:
    """Recorded disagreement only. Nothing is inferred from silence."""
    found = []
    for e in events:
        label = _DISSENT.get(e.event_type)
        negative = e.event_type == "community.feedback_submitted" and str(
            e.status or ""
        ).upper() in {"NO", "NOT_SATISFIED", "UNRESOLVED", "NEGATIVE", "DISSATISFIED"}
        if label or negative:
            found.append(
                {
                    "what": label or "The citizen reported that the problem remains",
                    "at": e.occurred_at.isoformat(),
                    "event_id": e.event_id,
                }
            )
    return found[-10:]


def case_context(
    snapshot: Snapshot,
    case: Row,
    *,
    events: list[Any],
    open_incidents: list[tuple[str, str]],
    next_action: str,
) -> dict[str, Any]:
    gid = str(case["id"])

    def own(rows: list[Row]) -> list[Row]:
        return [r for r in rows if str(r.get("grievance_id")) == gid]

    pending_approvals = sum(a["status"] == "PENDING" for a in own(snapshot.approvals))
    pending_evidence = sum(
        e["verification_status"] == "PENDING_REVIEW" for e in own(snapshot.evidence)
    )
    blockers = [title for _, title in open_incidents]
    if pending_approvals:
        blockers.append(f"{pending_approvals} approval(s) waiting for a decision")
    if pending_evidence:
        blockers.append(f"{pending_evidence} completion file(s) waiting for review")
    deadline = aware(case["sla_due_at"])
    return {
        "policy_version": case.get("policy_version") or "not recorded",
        "category_id": case["category_id"],
        "case_status": case["status"],
        "priority": case["priority"],
        # The official deadline is shown as it is. An escalation never moves it.
        "prior_deadline": deadline.isoformat() if deadline else None,
        "attempts": {
            "job_attempts": sum(int(j["attempt_count"] or 0) for j in own(snapshot.jobs)),
            "contractor_assignments": len(own(snapshot.assignments)),
            "messages": sum(c["direction"] == "out" for c in own(snapshot.communications)),
        },
        "dissent": dissent(events),
        "blockers": blockers,
        "next_permitted_action": next_action,
        "recent_events": [
            {
                "event_id": e.event_id,
                "event_type": e.event_type,
                "status": e.status,
                "at": e.occurred_at.isoformat(),
            }
            for e in events[-12:]
        ],
    }
