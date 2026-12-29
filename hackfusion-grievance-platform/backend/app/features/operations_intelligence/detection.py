"""Pure incident rules. Every finding cites the record that caused it."""

from __future__ import annotations

import uuid
from collections import defaultdict
from collections.abc import Iterable
from dataclasses import dataclass, field
from datetime import UTC, datetime, timedelta
from typing import Any

Row = dict[str, Any]

INCIDENT_NAMESPACE = uuid.UUID("6f0f7a52-2c39-5d55-9a60-1c4ad6a1c0de")

# Engineering defaults pending owner approval (DEC-034); the source plans define no values.
LEASE_GRACE = timedelta(minutes=5)
QUEUE_STALL = timedelta(minutes=30)
CASE_IDLE = timedelta(hours=72)
FAILURE_WINDOW = timedelta(hours=24)
FAILURE_THRESHOLD = 3
VERIFICATION_LIMIT = timedelta(hours=36)
APPROVAL_LIMIT = timedelta(hours=36)
ASSIGNMENT_FAILURE_THRESHOLD = 2
SYNC_GRACE = timedelta(minutes=15)

OPEN_GRIEVANCE = {
    "SUBMITTED",
    "TRIAGE_PENDING",
    "NEEDS_CLARIFICATION",
    "ASSIGNED",
    "IN_PROGRESS",
    "RESOLUTION_PENDING_REVIEW",
    "REOPENED",
}
OPEN_WORK_ORDER = {
    "ASSIGNED",
    "AWAITING_CONFIRMATION",
    "ACCEPTED",
    "IN_PROGRESS",
    "ON_HOLD",
    "COMPLETION_SUBMITTED",
    "OVERDUE",
}
FAILED_ASSIGNMENT = {"REJECTED", "EXPIRED"}
LIVE_ASSIGNMENT = {"PENDING_CONFIRMATION", "ACCEPTED", "IN_PROGRESS", "COMPLETED"}
PROVIDER_ERROR_MARKERS = (
    "PROVIDER",
    "RATE_LIMIT",
    "TIMEOUT",
    "TRANSPORT",
    "NETWORK",
    "NOT_CONFIGURED",
    "UNCONFIGURED",
)


@dataclass(frozen=True)
class Finding:
    category: str
    severity: str
    title: str
    subject: str
    source_table: str
    source_record_id: str
    source_event: str
    recommended_action: str
    authority_level: int
    evidence: tuple[tuple[str, str], ...]
    grievance_id: str | None = None
    department_id: str | None = None
    workflow_id: str | None = None
    work_order_id: str | None = None
    last_successful_activity_at: datetime | None = None
    recovery_operation: str | None = None
    recovery_target_id: str | None = None

    @property
    def dedup_key(self) -> str:
        return f"{self.category}:{self.subject}"

    @property
    def incident_id(self) -> uuid.UUID:
        return uuid.uuid5(INCIDENT_NAMESPACE, self.dedup_key)


@dataclass
class Snapshot:
    """Rows already limited to the caller's scope."""

    grievances: list[Row] = field(default_factory=list)
    jobs: list[Row] = field(default_factory=list)
    runs: list[Row] = field(default_factory=list)
    agents: list[Row] = field(default_factory=list)
    assignments: list[Row] = field(default_factory=list)
    work_orders: list[Row] = field(default_factory=list)
    evidence: list[Row] = field(default_factory=list)
    approvals: list[Row] = field(default_factory=list)
    communications: list[Row] = field(default_factory=list)
    uncertain_tools: list[Row] = field(default_factory=list)
    domain_events: list[Row] = field(default_factory=list)


def aware(value: datetime | None) -> datetime | None:
    return value.replace(tzinfo=UTC) if value is not None and value.tzinfo is None else value


def _text(value: Any) -> str:
    if isinstance(value, datetime):
        return value.astimezone(UTC).isoformat(timespec="seconds")
    return "not recorded" if value is None else str(value)


def _facts(**facts: Any) -> tuple[tuple[str, str], ...]:
    return tuple((k.replace("_", " ").capitalize(), _text(v)) for k, v in facts.items())


def _by(rows: Iterable[Row], key: str) -> dict[str, list[Row]]:
    grouped: dict[str, list[Row]] = defaultdict(list)
    for row in rows:
        if row.get(key) is not None:
            grouped[str(row[key])].append(row)
    return grouped


def _str(value: Any) -> str | None:
    return None if value is None else str(value)


def _priority_severity(priority: str | None) -> str:
    return "CRITICAL" if priority == "CRITICAL" else "HIGH" if priority == "HIGH" else "MEDIUM"


def is_provider_error(code: Any) -> bool:
    upper = str(code or "").upper()
    return any(marker in upper for marker in PROVIDER_ERROR_MARKERS)


def last_activity(snapshot: Snapshot) -> dict[str, datetime]:
    """Newest recorded activity for each grievance across all loaded sources."""
    latest: dict[str, datetime] = {}
    for rows in (
        snapshot.grievances,
        snapshot.jobs,
        snapshot.runs,
        snapshot.assignments,
        snapshot.work_orders,
        snapshot.evidence,
        snapshot.approvals,
        snapshot.communications,
        snapshot.domain_events,
    ):
        for row in rows:
            at, gid = aware(row.get("activity_at")), _str(row.get("grievance_id"))
            if at and gid and (gid not in latest or at > latest[gid]):
                latest[gid] = at
    return latest


def detect(snapshot: Snapshot, now: datetime) -> list[Finding]:
    """Run all rules and return at most one finding for each dedup key."""
    findings = [
        *_stalled(snapshot, now),
        *_employees(snapshot),
        *_repeated_failures(snapshot, now),
        *_providers(snapshot, now),
        *_contractor_timeouts(snapshot, now),
        *_overdue(snapshot, now),
        *_evidence(snapshot, now),
        *_approvals(snapshot, now),
        *_assignment_failures(snapshot),
        *_sync_failures(snapshot, now),
        *_projections(snapshot),
    ]
    unique: dict[str, Finding] = {}
    rank = {"LOW": 0, "MEDIUM": 1, "HIGH": 2, "CRITICAL": 3}
    for item in findings:
        held = unique.get(item.dedup_key)
        if held is None or rank[item.severity] > rank[held.severity]:
            unique[item.dedup_key] = item
    return list(unique.values())


def _stalled(s: Snapshot, now: datetime) -> Iterable[Finding]:
    uncertain = {str(t["grievance_id"]) for t in s.uncertain_tools if t.get("grievance_id")}
    latest = last_activity(s)
    stalled_cases: set[str] = set()
    for job in s.jobs:
        lease, due = aware(job.get("lease_until")), aware(job.get("next_retry_at"))
        gid = _str(job.get("grievance_id"))
        if job["status"] == "LEASED" and lease and lease < now - LEASE_GRACE:
            reason, since = "Worker lease expired before the job finished", lease
        elif job["status"] == "PENDING" and due and due < now - QUEUE_STALL:
            reason, since = "Job is due but no worker has claimed it", due
        else:
            continue
        if gid:
            stalled_cases.add(gid)
        retryable = job["job_type"] != "department_ai_turn" and gid not in uncertain
        yield Finding(
            category="STALLED_WORKFLOW",
            severity="HIGH" if now - since > timedelta(hours=2) else "MEDIUM",
            title=reason,
            subject=f"job:{job['id']}",
            source_table="app.workflow_jobs",
            source_record_id=str(job["id"]),
            source_event=f"workflow_job.{str(job['status']).lower()}",
            recommended_action=(
                "Check that the workflow worker is running, then retry this job."
                if retryable
                else "Reconcile the uncertain or inline operation by hand before any retry."
            ),
            authority_level=2 if retryable else 3,
            recovery_operation="RETRY_JOB" if retryable else None,
            recovery_target_id=str(job["id"]) if retryable else None,
            grievance_id=gid,
            department_id=_str(job.get("department_id")),
            workflow_id=_str(job.get("workflow_run_id")),
            last_successful_activity_at=aware(job.get("heartbeat_at")),
            evidence=_facts(
                job_type=job["job_type"],
                job_status=job["status"],
                waiting_since=since,
                attempts=job["attempt_count"],
                last_heartbeat=job.get("heartbeat_at"),
            ),
        )
    for g in s.grievances:
        gid = str(g["id"])
        seen = latest.get(gid)
        # Waiting on a citizen is not a system fault.
        if g["status"] not in OPEN_GRIEVANCE - {"NEEDS_CLARIFICATION"} or gid in stalled_cases:
            continue
        if seen and now - seen > CASE_IDLE:
            yield Finding(
                category="STALLED_WORKFLOW",
                severity=_priority_severity(g["priority"]),
                title="No recorded activity on an open grievance",
                subject=f"grievance:{gid}",
                source_table="app.grievances",
                source_record_id=gid,
                source_event="grievance.idle",
                recommended_action="Open the case and record the next action or its owner.",
                authority_level=1,
                grievance_id=gid,
                department_id=_str(g.get("department_id")),
                last_successful_activity_at=seen,
                evidence=_facts(
                    grievance_status=g["status"],
                    last_recorded_activity=seen,
                    idle_limit_hours=int(CASE_IDLE.total_seconds() // 3600),
                ),
            )


def _employees(s: Snapshot) -> Iterable[Finding]:
    open_cases = _by((g for g in s.grievances if g["status"] in OPEN_GRIEVANCE), "department_id")
    agents = {str(a["department_id"]): a for a in s.agents}
    for dept, cases in open_cases.items():
        agent = agents.get(dept)
        if agent and agent["status"] == "active" and agent.get("published"):
            continue
        state = (
            "not provisioned"
            if agent is None
            else str(agent["status"])
            if agent["status"] != "active"
            else "not published"
        )
        yield Finding(
            category="EMPLOYEE_UNAVAILABLE",
            severity="HIGH" if any(c["priority"] == "CRITICAL" for c in cases) else "MEDIUM",
            title=f"Department AI employee is {state}",
            subject=f"department:{dept}",
            source_table="app.department_agents",
            source_record_id=str(agent["id"]) if agent else dept,
            source_event="department_agent.unavailable",
            recommended_action=(
                "Ask a platform administrator to publish or resume the employee. "
                "Officers can continue these cases manually."
            ),
            authority_level=3,
            department_id=dept,
            last_successful_activity_at=aware(agent.get("last_success_at")) if agent else None,
            evidence=_facts(employee_state=state, open_grievances=len(cases)),
        )


def _repeated_failures(s: Snapshot, now: datetime) -> Iterable[Finding]:
    uncertain = {str(t["grievance_id"]) for t in s.uncertain_tools if t.get("grievance_id")}
    for job in s.jobs:
        if job["status"] != "DEAD_LETTER" and not (
            job["status"] in {"FAILED", "PENDING"} and job["attempt_count"] >= FAILURE_THRESHOLD
        ):
            continue
        gid = _str(job.get("grievance_id"))
        dead = job["status"] == "DEAD_LETTER"
        # Dead-letter retry needs the existing forced override, which stays a human decision.
        operation = (
            None
            if dead
            else "RETRY_JOB"
            if job["status"] == "FAILED" and gid not in uncertain
            else "STOP_JOB"
        )
        yield Finding(
            category="REPEATED_EXECUTION_FAILURE",
            severity="HIGH",
            title="Workflow job stopped after repeated failures"
            if dead
            else "Workflow job keeps failing",
            subject=f"job:{job['id']}",
            source_table="app.workflow_jobs",
            source_record_id=str(job["id"]),
            source_event=f"workflow_job.{str(job['status']).lower()}",
            recommended_action=(
                "Review the error. An administrator can force a retry in AI operations."
                if dead
                else "Correct the reported error, then retry once. Stop the job if it fails again."
            ),
            authority_level=3 if dead else 2,
            recovery_operation=operation,
            recovery_target_id=str(job["id"]) if operation else None,
            grievance_id=gid,
            department_id=_str(job.get("department_id")),
            workflow_id=_str(job.get("workflow_run_id")),
            evidence=_facts(
                job_type=job["job_type"],
                attempts=job["attempt_count"],
                last_error=job.get("last_error_code"),
            ),
        )
    recent_failed = [
        r
        for r in s.runs
        if r["status"] == "failed" and (aware(r["activity_at"]) or now) >= now - FAILURE_WINDOW
    ]
    for agent_id, runs in _by(recent_failed, "department_agent_id").items():
        if len(runs) < FAILURE_THRESHOLD:
            continue
        newest = max(runs, key=lambda r: aware(r["activity_at"]) or now)
        yield Finding(
            category="REPEATED_EXECUTION_FAILURE",
            severity="HIGH",
            title="Department AI employee is failing repeatedly",
            subject=f"agent:{agent_id}",
            source_table="app.department_ai_runs",
            source_record_id=str(newest["id"]),
            source_event="agent.execution.failed",
            recommended_action="Review the shared error code. Pause the employee if it persists.",
            authority_level=3,
            department_id=_str(newest.get("department_id")),
            workflow_id=_str(newest.get("workflow_run_id")),
            evidence=_facts(
                failed_runs_in_24h=len(runs),
                error_codes=", ".join(sorted({str(r.get("error_code") or "none") for r in runs})),
                newest_failure=newest["activity_at"],
            ),
        )


def _providers(s: Snapshot, now: datetime) -> Iterable[Finding]:
    groups: dict[tuple[str, str], list[Row]] = defaultdict(list)
    success: dict[str, datetime] = {}
    for c in s.communications:
        at = aware(c["activity_at"]) or now
        if c["status"] in {"SENT", "DELIVERED", "READ"}:
            success[c["channel"]] = max(at, success.get(c["channel"], at))
        elif at >= now - FAILURE_WINDOW and (
            c["status"] == "PROVIDER_NOT_CONFIGURED"
            or (c["status"] == "FAILED" and is_provider_error(c.get("error_code")))
        ):
            groups[(str(c["channel"]), str(c.get("department_id")))].append(c)
    for r in s.runs:
        at = aware(r["activity_at"]) or now
        if r["status"] == "completed":
            key = str(r["model_provider"])
            success[key] = max(at, success.get(key, at))
        elif (
            r["status"] == "failed"
            and at >= now - FAILURE_WINDOW
            and is_provider_error(r.get("error_code"))
        ):
            groups[(str(r["model_provider"]), str(r.get("department_id")))].append(r)
    for (provider, dept), rows in groups.items():
        newest = max(rows, key=lambda r: aware(r["activity_at"]) or now)
        newest_at = aware(newest["activity_at"]) or now
        if provider in success and success[provider] > newest_at:
            continue
        unconfigured = newest["status"] == "PROVIDER_NOT_CONFIGURED"
        yield Finding(
            category="PROVIDER_UNAVAILABLE",
            severity="HIGH" if len(rows) >= FAILURE_THRESHOLD else "MEDIUM",
            title=f"{provider.replace('_', ' ').title()} "
            + ("is not configured" if unconfigured else "requests are failing"),
            subject=f"provider:{provider}:department:{dept}",
            source_table=str(newest["source_table"]),
            source_record_id=str(newest["id"]),
            source_event="provider.request_failed",
            recommended_action=(
                "Ask an administrator to configure this provider. Use another channel for now."
                if unconfigured
                else "Check the provider status and credentials. Do not resend uncertain messages."
            ),
            authority_level=3,
            department_id=None if dept == "None" else dept,
            last_successful_activity_at=success.get(provider),
            evidence=_facts(
                failed_requests_in_24h=len(rows),
                last_error=newest.get("error_code") or newest["status"],
                last_failure=newest_at,
            ),
        )


def _contractor_timeouts(s: Snapshot, now: datetime) -> Iterable[Finding]:
    for case in _by(s.assignments, "grievance_id").values():
        newest = max(case, key=lambda a: aware(a["created_at"]) or now)
        deadline = aware(newest.get("confirmation_deadline"))
        waiting = newest["assignment_status"] == "PENDING_CONFIRMATION"
        if newest["assignment_status"] != "EXPIRED" and not (
            waiting and deadline and deadline < now
        ):
            continue
        yield Finding(
            category="CONTRACTOR_RESPONSE_TIMEOUT",
            severity="HIGH",
            title="Contractor did not respond before the deadline",
            subject=f"assignment:{newest['id']}",
            source_table="app.contractor_assignments",
            source_record_id=str(newest["id"]),
            source_event="contractor.assignment.timeout",
            recommended_action="Contact the contractor or choose another on the work-order page.",
            authority_level=3,
            grievance_id=_str(newest["grievance_id"]),
            department_id=_str(newest.get("department_id")),
            work_order_id=_str(newest.get("work_order_id")),
            last_successful_activity_at=aware(newest["created_at"]),
            evidence=_facts(
                assignment_status=newest["assignment_status"],
                response_deadline=deadline,
                call_attempts=newest.get("phone_fallback_attempts"),
                last_call_status=newest.get("phone_fallback_last_status"),
            ),
        )


def _overdue(s: Snapshot, now: datetime) -> Iterable[Finding]:
    for wo in s.work_orders:
        deadline = aware(wo.get("resolution_deadline"))
        if wo["status"] not in OPEN_WORK_ORDER or not deadline or deadline >= now:
            continue
        yield Finding(
            category="WORK_ORDER_OVERDUE",
            severity=_priority_severity(wo["priority"]),
            title="Work order passed its resolution deadline",
            subject=f"work_order:{wo['id']}",
            source_table="app.work_orders",
            source_record_id=str(wo["id"]),
            source_event="contractor.assignment.timeout",
            recommended_action="Get a revised completion date, or reassign with officer approval.",
            authority_level=3,
            grievance_id=_str(wo["grievance_id"]),
            department_id=_str(wo.get("department_id")),
            work_order_id=str(wo["id"]),
            last_successful_activity_at=aware(wo["activity_at"]),
            evidence=_facts(
                work_order=wo["work_order_number"],
                work_order_status=wo["status"],
                deadline=deadline,
                hours_overdue=round((now - deadline).total_seconds() / 3600, 1),
            ),
        )


def _evidence(s: Snapshot, now: datetime) -> Iterable[Finding]:
    evidence_by_assignment = _by(s.evidence, "assignment_id")
    for wo in s.work_orders:
        assignment = _str(wo.get("contractor_assignment_id"))
        if wo["status"] not in {"COMPLETION_SUBMITTED", "COMPLETED"} or not assignment:
            continue
        if evidence_by_assignment.get(assignment):
            continue
        yield Finding(
            category="EVIDENCE_MISSING",
            severity="HIGH",
            title="Work was reported complete without completion evidence",
            subject=f"work_order:{wo['id']}",
            source_table="app.work_orders",
            source_record_id=str(wo["id"]),
            source_event=f"work_order.{str(wo['status']).lower()}",
            recommended_action="Ask the contractor for completion evidence before closure.",
            authority_level=3,
            grievance_id=_str(wo["grievance_id"]),
            department_id=_str(wo.get("department_id")),
            work_order_id=str(wo["id"]),
            last_successful_activity_at=aware(wo["activity_at"]),
            evidence=_facts(
                work_order=wo["work_order_number"],
                work_order_status=wo["status"],
                completion_evidence_items=0,
            ),
        )
    for item in s.evidence:
        submitted = aware(item["submitted_at"])
        if (
            item["verification_status"] == "PENDING_REVIEW"
            and submitted
            and now - submitted > VERIFICATION_LIMIT
        ):
            yield Finding(
                category="VERIFICATION_DELAYED",
                severity="HIGH" if now - submitted > 2 * VERIFICATION_LIMIT else "MEDIUM",
                title="Completion evidence is waiting for review",
                subject=f"evidence:{item['id']}",
                source_table="app.contractor_completion_evidence",
                source_record_id=str(item["id"]),
                source_event="work_order.evidence_submitted",
                recommended_action="Review the before and after evidence and record a decision.",
                authority_level=3,
                grievance_id=_str(item["grievance_id"]),
                department_id=_str(item.get("department_id")),
                last_successful_activity_at=submitted,
                evidence=_facts(
                    submitted_at=submitted,
                    review_limit_hours=int(VERIFICATION_LIMIT.total_seconds() // 3600),
                ),
            )


def _approvals(s: Snapshot, now: datetime) -> Iterable[Finding]:
    for a in s.approvals:
        created, expires = aware(a["created_at"]), aware(a.get("expires_at"))
        if a["status"] != "PENDING" or created is None:
            continue
        expired = expires is not None and expires < now
        if not expired and now - created <= APPROVAL_LIMIT:
            continue
        yield Finding(
            category="APPROVAL_OVERDUE",
            severity="HIGH",
            title="Approval expired without a decision" if expired else "Approval is overdue",
            subject=f"approval:{a['id']}",
            source_table="app.ai_action_approvals",
            source_record_id=str(a["id"]),
            source_event="agent.approval.requested",
            recommended_action="Decide the request on the approvals page.",
            authority_level=3,
            grievance_id=_str(a["grievance_id"]),
            department_id=_str(a.get("department_id")),
            last_successful_activity_at=created,
            evidence=_facts(action_type=a["action_type"], requested_at=created, expires_at=expires),
        )


def _assignment_failures(s: Snapshot) -> Iterable[Finding]:
    for gid, rows in _by(s.assignments, "grievance_id").items():
        failed = [a for a in rows if a["assignment_status"] in FAILED_ASSIGNMENT]
        if len(failed) < ASSIGNMENT_FAILURE_THRESHOLD or any(
            a["assignment_status"] in LIVE_ASSIGNMENT for a in rows
        ):
            continue
        yield Finding(
            category="REPEATED_ASSIGNMENT_FAILURE",
            severity="HIGH",
            title="Several contractors declined or did not respond",
            subject=f"grievance:{gid}",
            source_table="app.contractor_assignments",
            source_record_id=str(failed[-1]["id"]),
            source_event="contractor.assignment.declined",
            recommended_action="Review contractor eligibility and assign manually.",
            authority_level=3,
            grievance_id=gid,
            department_id=_str(failed[-1].get("department_id")),
            evidence=_facts(
                failed_assignments=len(failed),
                outcomes=", ".join(str(a["assignment_status"]) for a in failed),
            ),
        )


def _sync_failures(s: Snapshot, now: datetime) -> Iterable[Finding]:
    published = {
        (str(e["assignment_id"]), str(e["event_type"]))
        for e in s.domain_events
        if e.get("assignment_id")
    }
    expected = {
        "ACCEPTED": "contractor.assignment.accepted",
        "REJECTED": "contractor.assignment.declined",
        "EXPIRED": "contractor.assignment.timeout",
    }
    for a in s.assignments:
        event = expected.get(a["assignment_status"])
        changed = aware(a["activity_at"])
        # Assignments without a work order predate the domain-event contract.
        if not event or not a.get("work_order_id") or not changed or now - changed < SYNC_GRACE:
            continue
        if (str(a["id"]), event) in published:
            continue
        yield Finding(
            category="EVENT_SYNC_FAILURE",
            severity="MEDIUM",
            title="Contractor decision has no matching work-order event",
            subject=f"assignment:{a['id']}",
            source_table="app.contractor_assignments",
            source_record_id=str(a["id"]),
            source_event=event,
            recommended_action="Ask an administrator to check events for this work order.",
            authority_level=3,
            grievance_id=_str(a["grievance_id"]),
            department_id=_str(a.get("department_id")),
            work_order_id=_str(a.get("work_order_id")),
            last_successful_activity_at=changed,
            evidence=_facts(assignment_status=a["assignment_status"], missing_event=event),
        )
    for c in s.communications:
        at = aware(c["activity_at"])
        if c["status"] not in {"UNKNOWN", "SENDING"} or not at or now - at < SYNC_GRACE:
            continue
        yield Finding(
            category="EVENT_SYNC_FAILURE",
            severity="HIGH",
            title="Message delivery result is uncertain",
            subject=f"message:{c['id']}",
            source_table=str(c["source_table"]),
            source_record_id=str(c["id"]),
            source_event="communication.uncertain",
            recommended_action="Confirm delivery with the provider or recipient before resending.",
            authority_level=3,
            grievance_id=_str(c.get("grievance_id")),
            department_id=_str(c.get("department_id")),
            last_successful_activity_at=None,
            evidence=_facts(channel=c["channel"], provider_state=c["status"], attempted_at=at),
        )
    for t in s.uncertain_tools:
        yield Finding(
            category="EVENT_SYNC_FAILURE",
            severity="HIGH",
            title="AI tool result is uncertain",
            subject=f"tool:{t['run_id']}:{t['call_id']}",
            source_table="app.department_ai_tool_invocations",
            source_record_id=str(t["call_id"])[:120],
            source_event="agent.tool.uncertain",
            recommended_action="Check whether the operation took effect before continuing.",
            authority_level=3,
            grievance_id=_str(t.get("grievance_id")),
            department_id=_str(t.get("department_id")),
            workflow_id=_str(t.get("workflow_run_id")),
            evidence=_facts(tool=t["tool_name"], attempted_at=t["activity_at"]),
        )


def _projections(s: Snapshot) -> Iterable[Finding]:
    assignments = {str(a["id"]): a for a in s.assignments}
    status_of = {str(g["id"]): g["status"] for g in s.grievances}
    allowed = {
        "ACCEPTED": {"ACCEPTED", "IN_PROGRESS", "ON_HOLD", "OVERDUE"},
        "REJECTED": {"REJECTED", "REASSIGNED", "CANCELLED"},
        "EXPIRED": {"OVERDUE", "REJECTED", "REASSIGNED", "CANCELLED", "AWAITING_CONFIRMATION"},
        "IN_PROGRESS": {"IN_PROGRESS", "ON_HOLD", "OVERDUE", "COMPLETION_SUBMITTED"},
        "COMPLETED": {"COMPLETED", "COMPLETION_SUBMITTED"},
    }
    for wo in s.work_orders:
        linked = assignments.get(str(wo.get("contractor_assignment_id")))
        case_status = status_of.get(str(wo["grievance_id"]))
        problems: list[str] = []
        if linked:
            state = str(linked["assignment_status"])
            if state in allowed and wo["status"] not in allowed[state]:
                problems.append(f"work order is {wo['status']} but the assignment is {state}")
            if linked["contractor_contact_id"] != wo["contractor_contact_id"]:
                problems.append("work order and assignment name different contractors")
        if case_status in {"RESOLVED", "CLOSED"} and wo["status"] in OPEN_WORK_ORDER:
            problems.append(f"grievance is {case_status} but the work order is {wo['status']}")
        if problems:
            yield Finding(
                category="INCONSISTENT_PROJECTION",
                severity="HIGH",
                title="Work order and case records disagree",
                subject=f"work_order:{wo['id']}",
                source_table="app.work_orders",
                source_record_id=str(wo["id"]),
                source_event="work_order.projection_mismatch",
                recommended_action="Correct the record on the work-order page.",
                authority_level=3,
                grievance_id=_str(wo["grievance_id"]),
                department_id=_str(wo.get("department_id")),
                work_order_id=str(wo["id"]),
                last_successful_activity_at=aware(wo["activity_at"]),
                evidence=_facts(work_order=wo["work_order_number"], mismatch="; ".join(problems)),
            )
