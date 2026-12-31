"""Pure metric calculations. A metric with an empty denominator has no value."""

from __future__ import annotations

from collections import Counter, defaultdict
from collections.abc import Iterable
from datetime import datetime
from statistics import median
from typing import Any

from app.features.operations_intelligence.detection import OPEN_GRIEVANCE, OPEN_WORK_ORDER, aware
from app.features.operations_intelligence.ledger import LedgerIncident

Row = dict[str, Any]


def _span(row: Row, start: str, end: str, unit: float) -> float | None:
    a, b = aware(row.get(start)), aware(row.get(end))
    # Negative spans come from corrected clocks and would distort the average.
    return (b - a).total_seconds() / unit if a and b and b >= a else None


def _average(
    key: str, label: str, unit: str, values: Iterable[float | None], denominator_label: str
) -> dict[str, Any]:
    clean = [v for v in values if v is not None]
    return {
        "key": key,
        "label": label,
        "unit": unit,
        "value": round(sum(clean) / len(clean), 2) if clean else None,
        "denominator": len(clean),
        "denominator_label": denominator_label,
        "note": f"Median {round(median(clean), 2)}. Average can be skewed by long cases."
        if clean
        else "No completed records in this period.",
    }


def _rate(
    key: str, label: str, hits: int, total: int, denominator_label: str, note: str | None = None
) -> dict[str, Any]:
    return {
        "key": key,
        "label": label,
        "unit": "percent",
        "value": round(100 * hits / total, 1) if total else None,
        "denominator": total,
        "denominator_label": denominator_label,
        "note": note if total else "No completed records in this period.",
    }


def compute_metrics(
    *,
    workflows: list[Row],
    jobs: list[Row],
    grievances: list[Row],
    assignments: list[Row],
    work_orders: list[Row],
    communications: list[Row],
    evidence: list[Row],
    incidents: Iterable[LedgerIncident],
    start: datetime,
    end: datetime,
) -> list[dict[str, Any]]:
    def within(value: datetime | None) -> bool:
        at = aware(value)
        return at is not None and start <= at <= end

    finished = [
        w
        for w in workflows
        if w["status"] in {"SUCCEEDED", "FAILED"} and within(w.get("completed_at"))
    ]
    succeeded = sum(w["status"] == "SUCCEEDED" for w in finished)
    period_jobs = [j for j in jobs if within(j["created_at"])]
    first_start: dict[str, datetime] = {}
    for w in workflows:
        if started := aware(w.get("started_at")):
            first_start[str(w["id"])] = started
    waits = [
        _span({"a": j["created_at"], "b": first_start.get(str(j["workflow_run_id"]))}, "a", "b", 60)
        for j in period_jobs
    ]
    answered = [a for a in assignments if within(a.get("confirmed_at"))]
    done = [w for w in work_orders if within(w.get("completed_at"))]
    messages = [c for c in communications if within(c["activity_at"]) and c["direction"] == "out"]
    attempted = [c for c in messages if c["status"] in {"SENT", "DELIVERED", "READ", "FAILED"}]
    delivered = sum(c["status"] in {"DELIVERED", "READ"} for c in attempted)
    unknown = sum(c["status"] in {"UNKNOWN", "UNCERTAIN", "SENDING", "QUEUED"} for c in messages)
    reviewed = [e for e in evidence if within(e.get("reviewed_at"))]
    settled = [g for g in grievances if within(g.get("resolved_at")) and g.get("sla_due_at")]
    on_time = sum(
        (aware(g["resolved_at"]) or end) <= (aware(g["sla_due_at"]) or start) for g in settled
    )
    closed_incidents = [i for i in incidents if within(i.resolved_at)]

    load: dict[str, Counter[str]] = defaultdict(Counter)
    for g in grievances:
        if g["status"] in OPEN_GRIEVANCE:
            load[g["department_name"]]["open_grievances"] += 1
    for w in work_orders:
        if w["status"] in OPEN_WORK_ORDER:
            load[w["department_name"]]["open_work_orders"] += 1

    run_label = "workflows that finished (succeeded or failed)"
    return [
        _rate(
            "workflow_success_rate", "Workflow success rate", succeeded, len(finished), run_label
        ),
        _rate(
            "workflow_failure_rate",
            "Workflow failure rate",
            len(finished) - succeeded,
            len(finished),
            run_label,
        ),
        _average(
            "workflow_duration",
            "Average workflow duration",
            "minutes",
            (_span(w, "started_at", "completed_at", 60) for w in finished),
            "finished workflows with a start time",
        ),
        _average(
            "queue_wait",
            "Queue wait time",
            "minutes",
            waits,
            "jobs whose workflow has a start time",
        ),
        {
            "key": "retry_frequency",
            "label": "Retry frequency",
            "unit": "per_run",
            "value": round(
                sum(max(0, j["attempt_count"] - 1) for j in period_jobs) / len(period_jobs), 2
            )
            if period_jobs
            else None,
            "denominator": len(period_jobs),
            "denominator_label": "jobs created",
            "note": "Attempts after the first. Forced retries reset the counter."
            if period_jobs
            else "No jobs in this period.",
        },
        {
            "key": "department_workload",
            "label": "Department workload",
            "unit": "count",
            "value": sum(c["open_grievances"] for c in load.values()),
            "denominator": len(load),
            "denominator_label": "departments with open work (current, not period-bound)",
            "breakdown": [
                {"department": name, **{k: c[k] for k in ("open_grievances", "open_work_orders")}}
                for name, c in sorted(load.items())
            ],
        },
        _average(
            "contractor_response_time",
            "Contractor response time",
            "hours",
            (_span(a, "created_at", "confirmed_at", 3600) for a in answered),
            "assignments with a recorded reply",
        ),
        _average(
            "work_order_completion_time",
            "Work-order completion time",
            "hours",
            (_span(w, "created_at", "completed_at", 3600) for w in done),
            "work orders completed",
        ),
        _rate(
            "communication_delivery_rate",
            "Communication delivery rate",
            delivered,
            len(attempted),
            "outbound messages accepted or refused by a provider",
            f"Accepted is not counted as delivered. {unknown} uncertain or queued excluded.",
        ),
        _average(
            "evidence_verification_time",
            "Evidence verification time",
            "hours",
            (_span(e, "submitted_at", "reviewed_at", 3600) for e in reviewed),
            "evidence items reviewed",
        ),
        _average(
            "incident_resolution_time",
            "Incident resolution time",
            "hours",
            (
                _span({"a": i.detected_at, "b": i.resolved_at}, "a", "b", 3600)
                for i in closed_incidents
            ),
            "incidents resolved",
        ),
        _rate(
            "sla_compliance",
            "SLA compliance",
            on_time,
            len(settled),
            "resolved grievances with an SLA deadline",
            "Open grievances are not counted.",
        ),
    ]
