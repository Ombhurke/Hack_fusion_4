"""Fold append-only `manager.incident.*` events into current incident state."""

from __future__ import annotations

import hashlib
import json
from dataclasses import dataclass, field
from datetime import datetime
from typing import Any

from app.features.operations_intelligence.detection import Finding

EVENT_PREFIX = "manager.incident."
DETECTED = "manager.incident.detected"
UPDATED = "manager.incident.updated"
REOPENED = "manager.incident.reopened"
RESOLVED = "manager.incident.resolved"
ACKNOWLEDGED = "manager.incident.acknowledged"
RECOVERY = "manager.incident.recovery_requested"
ESCALATED = "manager.incident.escalated"
ACTION_FAILED = "manager.incident.action_failed"

_STATUS_AFTER = {
    DETECTED: "OPEN",
    REOPENED: "OPEN",
    RESOLVED: "RESOLVED",
    ACKNOWLEDGED: "ACKNOWLEDGED",
    RECOVERY: "RECOVERY_REQUESTED",
    ESCALATED: "ESCALATED",
    ACTION_FAILED: "OPEN",
}


@dataclass
class LedgerIncident:
    incident_id: str
    finding: dict[str, Any]
    status: str
    detected_at: datetime
    resolved_at: datetime | None = None
    recoveries: int = 0
    escalation_level: int = 0
    review_due_at: datetime | None = None
    reviewer_role: str | None = None
    history: list[dict[str, Any]] = field(default_factory=list)


def finding_payload(finding: Finding) -> dict[str, Any]:
    payload = {
        key: getattr(finding, key)
        for key in (
            "category",
            "severity",
            "title",
            "source_table",
            "source_record_id",
            "source_event",
            "recommended_action",
            "authority_level",
            "grievance_id",
            "department_id",
            "workflow_id",
            "work_order_id",
            "recovery_operation",
            "recovery_target_id",
        )
    }
    seen = finding.last_successful_activity_at
    payload["dedup_key"] = finding.dedup_key
    payload["last_successful_activity_at"] = seen.isoformat() if seen else None
    payload["evidence"] = [{"label": label, "value": value} for label, value in finding.evidence]
    payload["fingerprint"] = fingerprint(finding)
    return payload


def fingerprint(finding: Finding) -> str:
    """Change marker that ignores counters which grow with time alone."""
    stable = [
        finding.severity,
        finding.title,
        finding.recovery_operation,
        [f for f in finding.evidence if f[0] != "Hours overdue"],
    ]
    return hashlib.sha256(json.dumps(stable, default=str).encode()).hexdigest()[:16]


def fold(rows: list[dict[str, Any]]) -> dict[str, LedgerIncident]:
    """Replay rows in `seq_id` order. Rows need seq_id, event_type, correlation_id, payload."""
    state: dict[str, LedgerIncident] = {}
    for row in sorted(rows, key=lambda r: r["seq_id"]):
        key, payload, kind = (
            str(row["correlation_id"]),
            row["safe_payload"] or {},
            row["event_type"],
        )
        incident = state.get(key)
        if incident is None:
            if kind != DETECTED:
                continue
            incident = state[key] = LedgerIncident(
                incident_id=key, finding={}, status="OPEN", detected_at=row["occurred_at"]
            )
        if kind in {DETECTED, UPDATED, REOPENED}:
            incident.finding = payload
        if kind == REOPENED:
            incident.detected_at, incident.resolved_at = row["occurred_at"], None
            incident.recoveries = incident.escalation_level = 0
            incident.review_due_at = incident.reviewer_role = None
        if kind == RESOLVED:
            incident.resolved_at = row["occurred_at"]
        if kind == RECOVERY:
            incident.recoveries += 1
        if kind == ESCALATED:
            packet = payload.get("packet") or {}
            due = packet.get("review_due_at")
            incident.escalation_level = int(packet.get("level") or 1)
            incident.review_due_at = datetime.fromisoformat(due) if due else None
            incident.reviewer_role = (packet.get("assigned_reviewer") or {}).get("role")
        incident.status = _STATUS_AFTER.get(kind, incident.status)
        incident.history.append(
            {
                "sequence": row["seq_id"],
                "event_type": kind,
                "occurred_at": row["occurred_at"],
                "actor_kind": row["actor_kind"],
                "status": incident.status,
                "note": payload.get("note"),
                "operation": payload.get("operation"),
                "outcome": payload.get("outcome"),
                "audit_reference": payload.get("audit_reference"),
            }
        )
    return state


@dataclass(frozen=True)
class LedgerWrite:
    event_type: str
    incident_id: str
    payload: dict[str, Any]


def plan_reconcile(
    findings: list[Finding],
    ledger: dict[str, LedgerIncident],
    *,
    may_resolve: bool,
) -> list[LedgerWrite]:
    """Decide the minimum set of writes that brings the ledger in line with detection."""
    writes: list[LedgerWrite] = []
    detected = {str(f.incident_id): f for f in findings}
    for key, finding in detected.items():
        held = ledger.get(key)
        payload = finding_payload(finding)
        if held is None:
            writes.append(LedgerWrite(DETECTED, key, payload))
        elif held.status == "RESOLVED":
            writes.append(LedgerWrite(REOPENED, key, payload))
        elif held.finding.get("fingerprint") != payload["fingerprint"]:
            writes.append(LedgerWrite(UPDATED, key, payload))
    if may_resolve:
        for key, held in ledger.items():
            if key not in detected and held.status != "RESOLVED":
                writes.append(
                    LedgerWrite(
                        RESOLVED,
                        key,
                        {
                            "note": "The condition is no longer present in the source records.",
                            "outcome": "CONDITION_CLEARED",
                            "grievance_id": held.finding.get("grievance_id"),
                            "department_id": held.finding.get("department_id"),
                            "severity": held.finding.get("severity"),
                            "category": held.finding.get("category"),
                        },
                    )
                )
    return writes
