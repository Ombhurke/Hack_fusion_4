"""The eighteen inspectable stages, each backed by recorded events or absent."""

from __future__ import annotations

import re
from collections.abc import Callable
from typing import Any

from app.features.operations_intelligence.schemas import OperationsEvent

Match = Callable[[OperationsEvent], bool]


def _type(pattern: str) -> Match:
    compiled = re.compile(pattern)
    return lambda e: bool(compiled.search(e.event_type))


def _status_change(*targets: str) -> Match:
    return lambda e: e.event_type == "grievance.status_changed" and e.status in targets


def _any(*rules: Match) -> Match:
    return lambda e: any(rule(e) for rule in rules)


STAGES: tuple[tuple[str, str, Match], ...] = (
    ("received", "Grievance received", _type(r"^grievance\.received$")),
    (
        "workflow_initialized",
        "Workflow initialized",
        _type(r"^workflow\.|classification_enqueued$|work_dispatched$"),
    ),
    (
        "employee_activated",
        "AI employee activated",
        _type(r"^agent\.execution\.|^department_employee\.work_(started|resumed)$"),
    ),
    (
        "classified",
        "Classification performed",
        _type(r"^grievance\.(classification_(validated|needs_review|failed)|classified)"),
    ),
    (
        "routed",
        "Department routing completed",
        _type(r"^grievance\.(assigned|routing_reviewed)$"),
    ),
    ("tools_invoked", "Tools invoked", _type(r"^agent\.tool\.")),
    (
        "tool_results",
        "Tool results received",
        _type(r"^agent\.tool\.(succeeded|failed|denied)$"),
    ),
    ("contractor_discovery", "Contractor discovery", _type(r"^contractor\.discovery\.")),
    (
        "assignment_requested",
        "Assignment requested",
        _type(r"^contractor\.(assignment\.created|acknowledgement\.requested)$"),
    ),
    (
        "contractor_response",
        "Contractor response",
        _type(r"^contractor\.(acknowledgement\.received|assignment\.(accepted|declined|timeout))$"),
    ),
    ("work_order", "Work-order lifecycle", _type(r"^work_order\.")),
    ("communications", "Communication records", lambda e: e.category == "communication"),
    ("evidence", "Evidence processing", _type(r"^EVIDENCE_SUBMITTED$")),
    ("verification", "Verification results", _type(r"^EVIDENCE_(APPROVED|REJECTED)$")),
    ("community", "Community decision", _type(r"^community\.")),
    (
        "officer_decision",
        "Officer decision",
        _type(r"^(agent\.approval\.completed|resolution\.)"),
    ),
    ("outcome", "Final outcome", _status_change("RESOLVED", "CLOSED")),
    (
        "citizen_notified",
        "Citizen notification",
        lambda e: e.category == "communication" and e.payload.get("audience") == "CITIZEN",
    ),
)

_FAILED = {"failed", "denied", "timeout", "rejected", "declined", "provider_not_configured"}
_PENDING = {"started", "running", "queued", "pending", "sending", "unknown", "uncertain", "sent"}


def build_stages(events: list[OperationsEvent]) -> list[dict[str, Any]]:
    """`events` must be oldest first. The newest event of a stage sets its state."""
    result: list[dict[str, Any]] = []
    for order, (key, label, match) in enumerate(STAGES, start=1):
        hits = [e for e in events if match(e)]
        state = "no_record"
        if hits:
            newest = hits[-1]
            outcome = str(
                newest.contractor_response or newest.delivery_status or newest.status or ""
            ).lower()
            if outcome in _FAILED or newest.event_type.endswith((".failed", ".timeout")):
                state = "failed"
            elif outcome in _PENDING:
                state = "in_progress"
            else:
                state = "recorded"
        result.append(
            {
                "order": order,
                "key": key,
                "label": label,
                "state": state,
                "first_at": hits[0].occurred_at if hits else None,
                "last_at": hits[-1].occurred_at if hits else None,
                "event_ids": [e.event_id for e in hits][-50:],
            }
        )
    return result
