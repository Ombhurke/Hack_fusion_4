"""Manager Agent and observability operations over existing LokSuno records."""

from __future__ import annotations

import logging
import uuid
from collections import Counter, defaultdict
from collections.abc import Iterable
from datetime import UTC, datetime, timedelta
from typing import Any

from fastapi import HTTPException, status

from app.core.auth import AuthenticatedCitizen
from app.core.config import Settings
from app.core.database import open_backend_service_transaction
from app.core.langfuse_tracing import redact_for_langfuse, redact_text
from app.features.audit.schemas import AuditEventInput, AuditOutcome
from app.features.audit.service import record_audit_event
from app.features.department_ai.operations_schemas import RetryJobRequest
from app.features.department_ai.operations_service import DepartmentOperationsService
from app.features.department_ai.proactive_monitoring import assess_sla_risk
from app.features.operations_intelligence import ledger as lg
from app.features.operations_intelligence import repository as repo
from app.features.operations_intelligence import schemas as sc
from app.features.operations_intelligence.detection import (
    OPEN_GRIEVANCE,
    OPEN_WORK_ORDER,
    UNCERTAIN_MESSAGE,
    Finding,
    Row,
    Snapshot,
    aware,
    detect,
)
from app.features.operations_intelligence.escalation import (
    FINAL_LEVEL,
    case_context,
    choose_reviewer,
    review_deadline,
)
from app.features.operations_intelligence.metrics import compute_metrics
from app.features.operations_intelligence.stages import build_stages

logger = logging.getLogger("loksuno.operations_intelligence")

MAX_RECOVERIES = 3
POLICY_VERSION = "manager-agent-v1"
_RECOVERIES = {"RETRY_JOB", "STOP_JOB", "PAUSE_CHANNEL", "LOWER_CONCURRENCY"}
_SEVERITY_SCORE = {"CRITICAL": 40, "HIGH": 30, "MEDIUM": 20, "LOW": 10}
_PRIORITY_SCORE = {"CRITICAL": 40, "HIGH": 30, "MEDIUM": 15, "LOW": 5}
_AUTHORITY: dict[str, int] = {
    "ACKNOWLEDGE": 2,
    "RETRY_JOB": 2,
    "STOP_JOB": 2,
    "PAUSE_CHANNEL": 2,
    "LOWER_CONCURRENCY": 2,
    "ESCALATE": 3,
    "RESOLVE": 3,
}


def _text(value: Any) -> str | None:
    return None if value is None else str(value)


# --- Incidents ---------------------------------------------------------------------------------


def _names(snapshot: Snapshot, loaded: repo.Loaded) -> tuple[dict[str, str], dict[str, str]]:
    refs = {str(g["id"]): str(g["tracking_ref"]) for g in snapshot.grievances}
    departments = {
        str(d["id"]): str(d["department_name"]) for d in loaded.rows.get("departments", [])
    }
    return refs, departments


def _to_incident(
    payload: dict[str, Any],
    *,
    incident_id: str,
    held: lg.LedgerIncident | None,
    active: bool,
    now: datetime,
    refs: dict[str, str],
    departments: dict[str, str],
) -> sc.Incident:
    gid, dept = payload.get("grievance_id"), payload.get("department_id")
    level = held.escalation_level if held and held.status == "ESCALATED" else 0
    late = bool(held and held.review_due_at and held.review_due_at < now)
    return sc.Incident(
        incident_id=uuid.UUID(incident_id),
        dedup_key=payload["dedup_key"],
        category=payload["category"],
        severity=payload["severity"],
        status=held.status if held and not (active and held.status == "RESOLVED") else "OPEN",  # type: ignore[arg-type]
        title=payload["title"],
        grievance_id=gid,
        tracking_ref=refs.get(str(gid)) if gid else None,
        department_id=dept,
        department_name=departments.get(str(dept)) if dept else None,
        workflow_id=payload.get("workflow_id"),
        work_order_id=payload.get("work_order_id"),
        source_table=payload["source_table"],
        source_record_id=payload["source_record_id"],
        source_event=payload["source_event"],
        detected_at=held.detected_at if held else now,
        last_successful_activity_at=payload.get("last_successful_activity_at"),
        evidence=payload.get("evidence", []),
        recommended_action=payload["recommended_action"],
        authority_level=payload["authority_level"],
        recovery_operation=payload.get("recovery_operation") if active else None,
        recovery_target_id=payload.get("recovery_target_id") if active else None,
        condition_active=active,
        escalation_level=level,
        review_due_at=held.review_due_at if held and level else None,
        assigned_reviewer_role=held.reviewer_role if held and level else None,
        human_intervention_required=bool(
            level and held and (held.reviewer_role is None or (level >= FINAL_LEVEL and late))
        ),
        recorded=held is not None,
        history=held.history if held else [],  # type: ignore[arg-type]
    )


def merge_incidents(
    findings: Iterable[Finding],
    held: dict[str, lg.LedgerIncident],
    *,
    now: datetime,
    refs: dict[str, str],
    departments: dict[str, str],
) -> list[sc.Incident]:
    found = {str(f.incident_id): f for f in findings}
    merged = [
        _to_incident(
            lg.finding_payload(f),
            incident_id=key,
            held=held.get(key),
            active=True,
            now=now,
            refs=refs,
            departments=departments,
        )
        for key, f in found.items()
    ]
    merged += [
        _to_incident(
            entry.finding,
            incident_id=key,
            held=entry,
            active=False,
            now=now,
            refs=refs,
            departments=departments,
        )
        for key, entry in held.items()
        if key not in found
    ]
    merged.sort(
        key=lambda i: (
            i.status == "RESOLVED",
            -_SEVERITY_SCORE[i.severity],
            i.detected_at,
            i.dedup_key,
        )
    )
    return merged


def _current(
    scope: repo.Scope, settings: Settings, now: datetime
) -> tuple[list[sc.Incident], Snapshot, repo.Loaded, dict[str, lg.LedgerIncident]]:
    with open_backend_service_transaction(settings) as conn:
        snapshot, loaded = repo.load_snapshot(conn, scope)
        held = repo.load_ledger(conn, scope)
    refs, departments = _names(snapshot, loaded)
    incidents = merge_incidents(
        detect(snapshot, now), held, now=now, refs=refs, departments=departments
    )
    return incidents, snapshot, loaded, held


def list_incidents(actor: AuthenticatedCitizen, settings: Settings) -> sc.IncidentListResponse:
    now = datetime.now(UTC)
    scope = repo.resolve_scope(actor, settings)
    incidents, _, loaded, _ = _current(scope, settings, now)
    return sc.IncidentListResponse(
        generated_at=now,
        total=len(incidents),
        items=incidents,
        unavailable_sources=loaded.unavailable,
        scope_truncated=scope.truncated,
    )


def reconcile(
    scope: repo.Scope, settings: Settings, *, actor_kind: str, actor_id: str
) -> sc.ReconcileResponse:
    """Bring the ledger in line with current records. Safe to repeat at any time."""
    now = datetime.now(UTC)
    with open_backend_service_transaction(settings) as conn:
        repo.lock_ledger(conn)
        snapshot, loaded = repo.load_snapshot(conn, scope)
        held = repo.load_ledger(conn, scope)
        findings = detect(snapshot, now)
        may_resolve = not loaded.unavailable and not scope.truncated
        writes = lg.plan_reconcile(findings, held, may_resolve=may_resolve)
        for write in writes:
            repo.append_ledger(conn, write, actor_kind=actor_kind, actor_id=actor_id)
        if writes:
            from app.features.operations_intelligence.manager_agent import diagnose_findings

            changed_ids = {
                w.incident_id
                for w in writes
                if w.event_type in {lg.DETECTED, lg.UPDATED, lg.REOPENED}
            }
            changed_findings = [f for f in findings if str(f.incident_id) in changed_ids]
            if changed_findings:
                diagnose_findings(
                    findings=changed_findings,
                    settings=settings,
                    actor_kind=actor_kind,
                    actor_id=actor_id,
                    use_model=False,
                    conn=conn,
                )
    counts = Counter(w.event_type for w in writes)
    return sc.ReconcileResponse(
        generated_at=now,
        detected=counts[lg.DETECTED],
        updated=counts[lg.UPDATED],
        reopened=counts[lg.REOPENED],
        resolved=counts[lg.RESOLVED],
        unchanged=len(findings) - counts[lg.DETECTED] - counts[lg.UPDATED] - counts[lg.REOPENED],
        auto_resolution_skipped=not may_resolve,
    )


def reconcile_for_actor(actor: AuthenticatedCitizen, settings: Settings) -> sc.ReconcileResponse:
    scope = repo.resolve_scope(actor, settings)
    kind = "admin" if scope.is_platform_admin or scope.is_department_admin else "officer"
    return reconcile(scope, settings, actor_kind=kind, actor_id=str(actor.user_id))


def run_system_check(settings: Settings) -> sc.ReconcileResponse:
    """Periodic worker entry point."""
    return reconcile(
        repo.system_scope(settings), settings, actor_kind="system", actor_id="manager_agent"
    )


def next_step_path(incident: sc.Incident) -> str | None:
    if incident.category in {
        "CONTRACTOR_RESPONSE_TIMEOUT",
        "WORK_ORDER_OVERDUE",
        "EVIDENCE_MISSING",
        "VERIFICATION_DELAYED",
        "REPEATED_ASSIGNMENT_FAILURE",
        "INCONSISTENT_PROJECTION",
    }:
        return "/officer/work-orders"
    if incident.category == "APPROVAL_OVERDUE":
        return "/officer/ai"
    return f"/officer/grievances/{incident.tracking_ref}" if incident.tracking_ref else None


def act_on_incident(
    actor: AuthenticatedCitizen,
    settings: Settings,
    operations: DepartmentOperationsService,
    incident_id: uuid.UUID,
    request: sc.IncidentActionRequest,
) -> sc.IncidentActionResponse:
    """Run one operation. Every attempt, including a refused one, leaves an audit record."""
    now = datetime.now(UTC)
    scope = repo.resolve_scope(actor, settings)
    incidents, snapshot, _, _ = _current(scope, settings, now)
    incident = next((i for i in incidents if i.incident_id == incident_id), None)
    if incident is None:
        raise HTTPException(status.HTTP_404_NOT_FOUND, "Incident not found.")
    is_admin = scope.is_platform_admin or scope.is_department_admin
    kind = "admin" if is_admin else "officer"
    operation, reason = request.operation, redact_text(request.reason, max_len=240)

    def audit(conn: Any, result: str, outcome: AuditOutcome) -> str | None:
        reference = record_audit_event(
            conn,
            AuditEventInput(
                grievance_id=uuid.UUID(incident.grievance_id) if incident.grievance_id else None,
                actor_user_id=actor.user_id,
                actor_kind=kind,  # type: ignore[arg-type]
                action=f"manager_incident.{operation.lower()}",
                target_table=incident.source_table,
                target_id=incident.source_record_id,
                policy_version=POLICY_VERSION,
                outcome=outcome,
                safe_metadata={
                    "incident_id": str(incident_id),
                    "authority_level": _AUTHORITY[operation],
                    # The audit sanitiser drops any key that contains "authorization".
                    "access_result": "DENIED" if outcome == "DENIED" else "ALLOWED",
                    "result": result,
                    "reason": reason,
                },
            ),
        )
        return str(reference) if reference else None

    # The evidence as it stood, so whoever decides later sees what the officer saw.
    packet = (
        _escalation_packet(actor, settings, scope, incident, incidents, snapshot, now)
        if operation == "ESCALATE"
        else None
    )

    def write(conn: Any, event_type: str, outcome: str, reference: str | None) -> datetime:
        return repo.append_ledger(
            conn,
            lg.LedgerWrite(
                event_type,
                str(incident_id),
                {
                    "operation": operation,
                    "outcome": outcome,
                    "note": reason,
                    "audit_reference": reference,
                    "grievance_id": incident.grievance_id,
                    "department_id": incident.department_id,
                    "severity": incident.severity,
                    "category": incident.category,
                }
                | ({"packet": packet} if packet else {}),
            ),
            actor_kind=kind,
            actor_id=str(actor.user_id),
        )

    def refuse(code: int, detail: str, outcome: AuditOutcome = "DENIED") -> HTTPException:
        with open_backend_service_transaction(settings, actor_user_id=actor.user_id) as conn:
            audit(conn, detail, outcome)
        return HTTPException(code, detail)

    recovery = operation in _RECOVERIES
    if recovery and not is_admin:
        raise refuse(403, "Only a department or platform administrator can run a recovery.")
    if recovery and (incident.recovery_target_id is None or not incident.condition_active):
        raise refuse(409, "No safe automated recovery applies to this incident.")
    if operation == "RETRY_JOB" and incident.recovery_operation != "RETRY_JOB":
        raise refuse(409, "This job cannot be retried safely in its current state.")
    if operation == "RESOLVE" and incident.condition_active:
        raise refuse(409, "The fault is still present, so it cannot be marked as resolved.")
    if incident.status == "RESOLVED" and operation != "RESOLVE":
        raise refuse(409, "This incident is already resolved.")
    if operation == "ESCALATE" and incident.escalation_level:
        # One packet for each level, and one level for each missed deadline.
        if incident.escalation_level >= FINAL_LEVEL:
            raise refuse(409, "This incident is already at the highest review level.")
        if incident.review_due_at and incident.review_due_at > now:
            raise refuse(409, "This incident is already escalated and its review is not late.")

    if operation in {"PAUSE_CHANNEL", "LOWER_CONCURRENCY"}:
        if incident.recovery_operation != operation or not incident.condition_active:
            raise refuse(409, "This control does not apply to this incident.")
        # Checked before anything is recorded, so a refusal leaves only its audit record.
        if not scope.is_platform_admin:
            raise refuse(403, "Only a platform administrator can change a channel or concurrency.")
        if operation == "LOWER_CONCURRENCY" and settings.workflow_worker_max_concurrency <= 1:
            raise refuse(409, "Jobs already run one at a time.")

    event_type = {
        "ACKNOWLEDGE": lg.ACKNOWLEDGED,
        "ESCALATE": lg.ESCALATED,
        "RESOLVE": lg.RESOLVED,
    }.get(operation, lg.RECOVERY)
    limit_reached = False
    control_message = ""
    reference: str | None = None
    occurred_at = now
    with open_backend_service_transaction(settings, actor_user_id=actor.user_id) as conn:
        repo.lock_ledger(conn)
        held = repo.load_ledger(conn, scope, str(incident_id)).get(str(incident_id))
        if held is None:
            # Acting on a fault that no periodic check has recorded yet.
            source = {i.incident_id: i for i in incidents}[incident_id]
            repo.append_ledger(
                conn,
                lg.LedgerWrite(lg.DETECTED, str(incident_id), _payload_from_incident(source)),
                actor_kind=kind,
                actor_id=str(actor.user_id),
            )
        elif held.status == "RESOLVED" and not incident.condition_active:
            raise HTTPException(409, "This incident is already resolved.")
        elif packet and held.status == "ESCALATED" and held.escalation_level >= packet["level"]:
            # Someone else escalated it a moment ago.
            raise HTTPException(409, "This incident is already escalated.")
        elif held.status == "RESOLVED":
            repo.append_ledger(
                conn,
                lg.LedgerWrite(lg.REOPENED, str(incident_id), _payload_from_incident(incident)),
                actor_kind=kind,
                actor_id=str(actor.user_id),
            )
        limit_reached = recovery and held is not None and held.recoveries >= MAX_RECOVERIES
        if not limit_reached:
            # Recording the request first leaves a trace even if the recovery call is interrupted.
            reference = audit(conn, "REQUESTED" if recovery else "RECORDED", "SUCCEEDED")
            occurred_at = write(
                conn, event_type, "REQUESTED" if recovery else "RECORDED", reference
            )
    if limit_reached:
        raise refuse(409, f"The limit of {MAX_RECOVERIES} recoveries is reached. Escalate instead.")

    if operation in {"PAUSE_CHANNEL", "LOWER_CONCURRENCY"}:
        from app.features.operations_intelligence.controls import change_control

        changed = change_control(
            actor,
            settings,
            sc.ControlRequest(
                operation=operation,  # type: ignore[arg-type]
                target=incident.recovery_target_id,  # type: ignore[arg-type]
                reason=reason,
                minutes=request.minutes,
                concurrency_limit=1 if operation == "LOWER_CONCURRENCY" else None,
            ),
            is_platform_admin=scope.is_platform_admin,
            incident_id=str(incident_id),
        )
        reference = changed.audit_reference
        control_message = changed.message
    elif recovery:
        reference = _run_recovery(
            actor, settings, operations, incident, operation, reason, audit, write
        )
    messages = {
        "ACKNOWLEDGE": "Incident acknowledged.",
        "RETRY_JOB": "The job is queued again. The incident stays open until the job recovers.",
        "STOP_JOB": "The job is stopped and moved to the dead-letter list.",
        "PAUSE_CHANNEL": control_message,
        "LOWER_CONCURRENCY": control_message,
        "ESCALATE": _escalation_message(packet),
        "RESOLVE": "Incident resolved.",
    }
    return sc.IncidentActionResponse(
        incident_id=incident_id,
        operation=operation,
        authority_level=_AUTHORITY[operation],  # type: ignore[arg-type]
        authorization_result="ALLOWED",
        execution_result="SUCCEEDED",
        target=f"{incident.source_table}:{incident.source_record_id}",
        occurred_at=occurred_at,
        audit_reference=reference,
        message=messages[operation],
        next_step_path=next_step_path(incident) if operation == "ESCALATE" else None,
        escalation_packet=packet,
    )


def _escalation_packet(
    actor: AuthenticatedCitizen,
    settings: Settings,
    scope: repo.Scope,
    incident: sc.Incident,
    incidents: list[sc.Incident],
    snapshot: Snapshot,
    now: datetime,
) -> dict[str, Any]:
    level = min(incident.escalation_level + 1, FINAL_LEVEL)
    case = next((g for g in snapshot.grievances if str(g["id"]) == incident.grievance_id), None)
    packet = _payload_from_incident(incident) | {
        "tracking_ref": incident.tracking_ref,
        "department_name": incident.department_name,
        "level": level,
        "review_due_at": review_deadline(case, level=level, now=now).isoformat(),
        "manager_policy_version": POLICY_VERSION,
    }
    excluded = {str(actor.user_id)}
    if case:
        excluded.add(str(case.get("assigned_officer_id")))
        rows, _ = repo.load_events(
            actor,
            settings,
            _narrow(scope, str(case["id"])),
            repo.EventFilter(),
            limit=HISTORY_LIMIT,
            oldest_first=False,
        )
        related = [
            (str(i.incident_id), i.title)
            for i in incidents
            if i.grievance_id == incident.grievance_id
            and i.incident_id != incident.incident_id
            and i.condition_active
        ]
        packet |= case_context(
            snapshot,
            case,
            events=[to_event(r) for r in reversed(rows)],
            open_incidents=related,
            next_action=next_permitted_action(_action_facts(snapshot, case)),
        )
    reviewer = None
    if incident.department_id:
        with open_backend_service_transaction(settings) as conn:
            people = repo.load_reviewers(conn, incident.department_id)
        reviewer = choose_reviewer(people, level=level, excluded=excluded)
    # A missing reviewer is shown as such. The packet never invents or grants a permission.
    return packet | {"assigned_reviewer": reviewer}


def _action_facts(snapshot: Snapshot, case: Row) -> Row:
    gid = str(case["id"])
    own = [a for a in snapshot.assignments if str(a["grievance_id"]) == gid]
    newest = max(own, key=lambda a: a["created_at"], default=None)
    return {
        "status": case["status"],
        "pending_approvals": sum(
            a["status"] == "PENDING" and str(a["grievance_id"]) == gid for a in snapshot.approvals
        ),
        "pending": sum(
            e["verification_status"] == "PENDING_REVIEW" and str(e["grievance_id"]) == gid
            for e in snapshot.evidence
        ),
        "assignment_status": newest["assignment_status"] if newest else None,
    }


def _escalation_message(packet: dict[str, Any] | None) -> str:
    if packet is None:
        return ""
    who = (packet["assigned_reviewer"] or {}).get("role")
    due = str(packet["review_due_at"])[:16].replace("T", " ")
    if who is None:
        return "Escalated, but no independent reviewer is available. A person must assign one."
    return f"Escalated to level {packet['level']} for an independent {who}, due {due} UTC."


def _payload_from_incident(incident: sc.Incident) -> dict[str, Any]:
    payload = incident.model_dump(
        mode="json",
        include={
            "dedup_key",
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
            "last_successful_activity_at",
            "evidence",
        },
    )
    return payload


def _run_recovery(
    actor: AuthenticatedCitizen,
    settings: Settings,
    operations: DepartmentOperationsService,
    incident: sc.Incident,
    operation: str,
    reason: str,
    audit: Any,
    write: Any,
) -> str | None:
    job_id = uuid.UUID(str(incident.recovery_target_id))
    note = f"Manager Agent recovery: {reason}"[:500]
    failure: HTTPException | None = None
    result, outcome = "SUCCEEDED", "SUCCEEDED"
    try:
        if operation == "RETRY_JOB":
            operations.retry_job(actor, job_id, RetryJobRequest(force=False, reason=note))
        else:
            operations.dead_letter_job(actor, job_id, note)
    except HTTPException as exc:
        failure = exc
        result, outcome = str(exc.detail), "DENIED" if exc.status_code == 403 else "FAILED"
    except Exception as exc:
        logger.exception("Manager recovery %s could not be confirmed", operation)
        result, outcome = f"UNCERTAIN: {type(exc).__name__}", "FAILED"
        failure = HTTPException(502, "The recovery result could not be confirmed. Check the job.")
    with open_backend_service_transaction(settings, actor_user_id=actor.user_id) as conn:
        reference: str | None = audit(conn, result, outcome)
        if failure:
            repo.lock_ledger(conn)
            write(conn, lg.ACTION_FAILED, result.split(":")[0][:80], reference)
    if failure:
        raise failure
    return reference


# --- Overview ----------------------------------------------------------------------------------


def _backlog_status(jobs: list[Row], now: datetime) -> tuple[sc.SyncStatus, str]:
    overdue = [
        now - due
        for j in jobs
        if j["status"] == "PENDING" and (due := aware(j.get("next_retry_at"))) and due < now
    ]
    if not overdue:
        return "live", "No due job is waiting for the worker."
    oldest = max(overdue)
    minutes = int(oldest.total_seconds() // 60)
    if oldest < timedelta(minutes=1):
        return "live", "The worker is keeping up with the queue."
    if oldest < timedelta(minutes=10):
        return "delayed", f"The oldest due job has waited {minutes} min."
    return (
        "stale",
        f"The oldest due job has waited {minutes} min. Check that the worker is running.",
    )


def channel_health(
    channel: str, configured: bool, config_note: str, rows: list[Row], now: datetime
) -> sc.ChannelHealth:
    """A provider is live only when a recent delivery proves it."""

    def newest(states: set[str]) -> datetime | None:
        times = [aware(r["activity_at"]) for r in rows if r["status"] in states]
        return max((t for t in times if t), default=None)

    success, failure = newest({"SENT", "DELIVERED", "READ", "RECEIVED"}), newest({"FAILED"})
    if not configured:
        state, note = "unavailable", config_note
    elif failure and (success is None or failure > success):
        state, note = "failed", "The latest request to this provider failed."
    elif success is None:
        state, note = "unavailable", "Configured, but no successful delivery is recorded."
    elif now - success > timedelta(hours=24):
        state, note = "stale", "No successful delivery in the last 24 hours."
    else:
        state, note = "live", "A delivery succeeded in the last 24 hours."
    return sc.ChannelHealth(
        channel=channel,
        status=state,  # type: ignore[arg-type]
        note=note,
        last_success_at=success,
        last_failure_at=failure,
        uncertain_count=sum(r["status"] in UNCERTAIN_MESSAGE for r in rows),
    )


def get_overview(actor: AuthenticatedCitizen, settings: Settings) -> sc.OverviewResponse:
    from app.features.department_ai.integration_bridge import get_integration_readiness

    now = datetime.now(UTC)
    scope = repo.resolve_scope(actor, settings)
    incidents, s, loaded, _ = _current(scope, settings, now)
    readiness = {
        item.subsystem: item for item in get_integration_readiness(actor, settings).subsystems
    }
    missing = set(loaded.unavailable)
    workflows = loaded.rows.get("workflows", [])
    states = Counter(w["status"] for w in workflows)
    backlog, backlog_note = _backlog_status(s.jobs, now)

    def metric(
        key: str, label: str, value: int, source: str, name: str, state: sc.SyncStatus = "live"
    ) -> sc.LiveMetric:
        unreadable = name in missing
        return sc.LiveMetric(
            key=key,
            label=label,
            value=None if unreadable else value,
            source=source,
            status="unavailable" if unreadable else state,
        )

    active_agents = [a for a in s.agents if a["status"] == "active" and a["published"]]
    overdue = sum(
        g["status"] in OPEN_GRIEVANCE and bool((due := aware(g["sla_due_at"])) and due < now)
        for g in s.grievances
    )
    runs, cases = "app.workflow_runs", "app.grievances"
    unresolved = sum(i.status != "RESOLVED" for i in incidents)
    metrics = [
        metric(
            "active_workflows",
            "Active workflows",
            states["QUEUED"] + states["RUNNING"] + states["WAITING_HUMAN"],
            runs,
            "workflows",
            backlog,
        ),
        metric("running", "Running", states["RUNNING"], runs, "workflows", backlog),
        metric("queued", "Queued", states["QUEUED"], runs, "workflows", backlog),
        metric("completed", "Completed", states["SUCCEEDED"], runs, "workflows", backlog),
        metric("failed", "Failed", states["FAILED"], runs, "workflows", backlog),
        metric(
            "paused", "Waiting for a person", states["WAITING_HUMAN"], runs, "workflows", backlog
        ),
        metric(
            "active_employees",
            "Active AI employees",
            len(active_agents),
            "app.department_agents",
            "agents",
        ),
        metric(
            "unavailable_employees",
            "Unavailable AI employees",
            len(s.agents) - len(active_agents),
            "app.department_agents",
            "agents",
        ),
        metric("pending_incidents", "Pending incidents", unresolved, "Manager Agent", "jobs"),
        metric("overdue_grievances", "Overdue grievances", overdue, cases, "grievances"),
        metric(
            "pending_evidence",
            "Evidence awaiting review",
            sum(e["verification_status"] == "PENDING_REVIEW" for e in s.evidence),
            "app.contractor_completion_evidence",
            "evidence",
        ),
    ]
    by_channel: dict[str, list[Row]] = defaultdict(list)
    for row in s.communications:
        by_channel[str(row["channel"])].append(row)

    def configured(name: str) -> tuple[bool, str]:
        item = readiness.get(name)
        return (
            bool(item and item.status in {"operational", "configured_unverified"}),
            item.note if item else "No configuration information.",
        )

    voice_rows = [*by_channel["PHONE_CALL"], *repo.load_voice_bridge_channel_rows(scope)]
    channels = [
        channel_health(
            "WhatsApp", *configured("python_meta_whatsapp"), by_channel["WHATSAPP"], now
        ),
        channel_health("Email", *configured("python_email_smtp"), by_channel["EMAIL"], now),
        channel_health("Voice", *configured("python_twilio_voice"), voice_rows, now),
        _mailbox_health(loaded.rows.get("mailboxes", []), now),
    ]
    open_orders = [w for w in s.work_orders if w["status"] in OPEN_WORK_ORDER]
    load: dict[str, list[Row]] = defaultdict(list)
    for order in open_orders:
        if order["contractor_contact_id"]:
            load[str(order["contractor_contact_id"])].append(order)
    people = {str(c["id"]): c for c in loaded.rows.get("contractors", [])}
    contractors = [
        sc.ContractorLoad(
            contractor_id=key,
            name=str((people.get(key) or {}).get("full_name") or "Name unavailable"),
            active_work_orders=len(orders),
            overdue_work_orders=sum(
                bool((d := aware(o["resolution_deadline"])) and d < now) for o in orders
            ),
            capacity=(people.get(key) or {}).get("max_concurrent_work_orders"),
        )
        for key, orders in sorted(load.items(), key=lambda item: -len(item[1]))
    ]

    def source(label: str, name: str, column: str = "activity_at") -> sc.SourceFreshness:
        if name in missing:
            return sc.SourceFreshness(
                source=label, status="unavailable", note="This source could not be read."
            )
        times = [t for r in loaded.rows.get(name, []) if (t := aware(r.get(column)))]
        return sc.SourceFreshness(
            source=label,
            status="live",
            last_record_at=max(times, default=None),
            note="Read directly from the database."
            if times
            else "Read directly from the database. No records yet.",
        )

    queue = source("Workflow queue", "jobs", "updated_at")
    if queue.status == "live":
        queue = queue.model_copy(update={"status": backlog, "note": backlog_note})
    return sc.OverviewResponse(
        generated_at=now,
        scope="platform_admin" if scope.is_platform_admin else "department_staff",
        metrics=metrics,
        channels=channels,
        contractors=contractors[:50],
        sources=[
            source("Grievances", "grievances"),
            queue,
            source("AI executions", "runs"),
            source("Work orders", "work_orders"),
            source("Work-order events", "domain_events"),
            source("Completion evidence", "evidence"),
            source("Contractor messages", "communication_logs"),
            sc.SourceFreshness(
                source="Event outbox",
                status="unavailable",
                note="The application role has no access to app.outbox_events.",
            ),
        ],
        scope_truncated=scope.truncated,
    )


def _mailbox_health(rows: list[Row], now: datetime) -> sc.ChannelHealth:
    synced = max((t for r in rows if (t := aware(r["last_sync_at"]))), default=None)
    if not rows:
        state, note = "unavailable", "No department mailbox is connected."
    elif any(r["failing"] for r in rows):
        state, note = "failed", "At least one mailbox reports a synchronisation error."
    elif synced is None:
        state, note = "unavailable", "Connected, but no synchronisation is recorded."
    elif now - synced > timedelta(minutes=15):
        state, note = "stale", "The last mailbox synchronisation is more than 15 minutes old."
    else:
        state, note = "live", "Mailbox synchronised in the last 15 minutes."
    return sc.ChannelHealth(
        channel="Department mailbox",
        status=state,  # type: ignore[arg-type]
        note=note,
        last_success_at=synced,
    )


# --- Briefing and metrics ----------------------------------------------------------------------


def get_briefing(actor: AuthenticatedCitizen, settings: Settings) -> sc.BriefingResponse:
    now = datetime.now(UTC)
    scope = repo.resolve_scope(actor, settings)
    incidents, snapshot, loaded, _ = _current(scope, settings, now)
    return build_briefing(incidents, snapshot, now, loaded.unavailable)


def build_briefing(
    incidents: list[sc.Incident], snapshot: Snapshot, now: datetime, unavailable: list[str]
) -> sc.BriefingResponse:
    active = [i for i in incidents if i.status != "RESOLVED" and i.condition_active]
    open_cases = [g for g in snapshot.grievances if g["status"] in OPEN_GRIEVANCE]
    priorities = {str(g["id"]): str(g["priority"]) for g in open_cases}

    groups: dict[tuple[str, str], list[sc.Incident]] = defaultdict(list)
    for i in active:
        groups[(i.category, i.department_name or "Platform")].append(i)
    bottlenecks = [
        sc.Bottleneck(
            label=f"{category.replace('_', ' ').capitalize()} in {department}",
            count=len(items),
            oldest_at=min(
                (i.last_successful_activity_at or i.detected_at for i in items), default=None
            ),
            incident_ids=[i.incident_id for i in items][:50],
        )
        for (category, department), items in sorted(groups.items(), key=lambda g: -len(g[1]))
    ][:8]

    risks: list[sc.SlaRiskItem] = []
    due = [(aware(g["sla_due_at"]), g) for g in open_cases if g.get("sla_due_at")]
    for deadline, g in sorted(due, key=lambda item: item[0] or now)[:20]:
        assert deadline is not None
        created = aware(g["created_at"]) or now
        remaining = (deadline - now).total_seconds() / 3600
        assessment = assess_sla_risk(
            department_id=str(g["department_code"]),
            category_id=str(g["category_id"]),
            remaining_hours=remaining,
            sla_total_hours=(deadline - created).total_seconds() / 3600,
            case_age_hours=(now - created).total_seconds() / 3600,
        )
        if assessment.risk_level in {"HIGH", "CRITICAL"}:
            risks.append(
                sc.SlaRiskItem(
                    grievance_id=str(g["id"]),
                    tracking_ref=str(g["tracking_ref"]),
                    priority=str(g["priority"]),
                    risk=assessment.risk_level,  # type: ignore[arg-type]
                    remaining_hours=round(remaining, 1),
                    factors=list(assessment.risk_factors),
                )
            )

    at_risk = {r.grievance_id for r in risks}
    scored: list[tuple[int, list[str], sc.Incident]] = []
    for i in active:
        points = _SEVERITY_SCORE[i.severity]
        reasons = [f"{i.severity.lower()} incident (+{points})"]
        priority = priorities.get(i.grievance_id or "")
        if priority:
            points += _PRIORITY_SCORE[priority]
            reasons.append(f"{priority.lower()} grievance (+{_PRIORITY_SCORE[priority]})")
        if i.grievance_id in at_risk:
            points += 20
            reasons.append("SLA at risk (+20)")
        scored.append((points, reasons, i))
    scored.sort(key=lambda item: (-item[0], item[2].detected_at, item[2].dedup_key))

    summary = [
        f"{len(open_cases)} open grievances and {len(active)} active incidents in your scope."
    ]
    critical = sum(i.severity == "CRITICAL" for i in active)
    if critical:
        summary.append(f"{critical} incidents are critical.")
    if bottlenecks:
        summary.append(f"Largest group: {bottlenecks[0].label} ({bottlenecks[0].count}).")
    if risks:
        summary.append(f"{len(risks)} grievances have passed or may miss their SLA deadline.")
    if unavailable:
        summary.append("Some sources could not be read, so this briefing may be incomplete.")
    return sc.BriefingResponse(
        generated_at=now,
        summary=summary,
        bottlenecks=bottlenecks,
        sla_risks=risks,
        sla_unknown_count=sum(not g.get("sla_due_at") for g in open_cases),
        recommendations=[
            sc.Recommendation(
                rank=rank,
                incident_id=i.incident_id,
                title=f"{i.title} ({i.tracking_ref})" if i.tracking_ref else i.title,
                action=i.recommended_action,
                authority_level=i.authority_level,
                score=points,
                score_factors=reasons,
            )
            for rank, (points, reasons, i) in enumerate(scored[:10], start=1)
        ],
        unavailable_sources=unavailable,
    )


def get_metrics(
    actor: AuthenticatedCitizen, settings: Settings, period_days: int
) -> sc.MetricsResponse:
    now = datetime.now(UTC)
    start = now - timedelta(days=period_days)
    scope = repo.resolve_scope(actor, settings)
    with open_backend_service_transaction(settings) as conn:
        s, loaded = repo.load_snapshot(
            conn,
            scope,
            only=(
                "grievances",
                "jobs",
                "workflows",
                "assignments",
                "work_orders",
                "evidence",
                "communication_logs",
                "whatsapp_dispatches",
                "department_email",
            ),
        )
        held = repo.load_ledger(conn, scope)
    return sc.MetricsResponse(
        generated_at=now,
        period_start=start,
        period_end=now,
        period_days=period_days,
        metrics=[
            sc.AnalyticMetric(**m)
            for m in compute_metrics(
                workflows=loaded.rows.get("workflows", []),
                jobs=s.jobs,
                grievances=s.grievances,
                assignments=s.assignments,
                work_orders=s.work_orders,
                communications=s.communications,
                evidence=s.evidence,
                incidents=held.values(),
                start=start,
                end=now,
            )
        ],
        unavailable_sources=loaded.unavailable,
        scope_truncated=scope.truncated,
    )


# --- Timeline and execution --------------------------------------------------------------------


def to_event(row: Row) -> sc.OperationsEvent:
    payload = row["payload"] if isinstance(row["payload"], dict) else {}
    return sc.OperationsEvent(
        event_id=str(row["event_id"]),
        event_type=str(row["event_type"]),
        occurred_at=row["occurred_at"],
        correlation_id=str(row["correlation_id"] or row["grievance_id"] or row["event_id"]),
        grievance_id=_text(row["grievance_id"]) or "",
        work_order_id=_text(row["work_order_id"]),
        assignment_id=_text(row["assignment_id"]),
        contractor_id=_text(row["contractor_id"]),
        status=_text(row["status"]),
        delivery_status=_text(row["delivery_status"]),
        contractor_response=_text(row["contractor_response"]),
        source_group=row["source_group"],
        category=row["category"],
        severity=row["severity"],
        tracking_ref=_text(row["tracking_ref"]),
        department_id=_text(row["resolved_department_id"]),
        workflow_id=_text(row["workflow_id"]),
        source_table=row["source_table"],
        payload=redact_for_langfuse(payload),
    )


def encode_cursor(row: Row) -> str:
    return f"{row['occurred_at'].astimezone(UTC).isoformat()}|{row['event_id']}"


def decode_cursor(raw: str | None) -> tuple[datetime, str] | None:
    if not raw:
        return None
    stamp, separator, event_id = raw.partition("|")
    try:
        at = datetime.fromisoformat(stamp)
    except ValueError:
        at = None
    if at is None or at.tzinfo is None or not separator or not event_id:
        raise HTTPException(422, "The cursor is not valid.")
    return at, event_id


def resolve_case(scope: repo.Scope, settings: Settings, reference: str) -> Row:
    with open_backend_service_transaction(settings) as conn:
        row = conn.execute(
            "SELECT g.id, g.tracking_ref, g.status, to_jsonb(g)->>'policy_version' "
            "FROM app.grievances g WHERE g.tracking_ref = %s OR g.id::text = lower(%s)",
            (reference, reference),
        ).fetchone()
    # Same answer for "missing" and "not yours", so references cannot be probed.
    if row is None or not (scope.is_platform_admin or str(row[0]) in scope.grievance_ids):
        raise HTTPException(status.HTTP_404_NOT_FOUND, "Grievance not found.")
    return {
        "id": str(row[0]),
        "tracking_ref": str(row[1]),
        "status": str(row[2]),
        "policy_version": _text(row[3]),
    }


def _narrow(scope: repo.Scope, grievance_id: str) -> repo.Scope:
    """Limit a scope to one case. Never keeps department-wide or platform-wide rows."""
    return repo.Scope(
        is_platform_admin=False,
        is_department_admin=scope.is_department_admin,
        department_ids=(),
        grievance_ids=(grievance_id,),
    )


def get_timeline(
    actor: AuthenticatedCitizen,
    settings: Settings,
    filters: repo.EventFilter,
    *,
    grievance_ref: str | None,
    limit: int,
) -> sc.TimelineResponse:
    now = datetime.now(UTC)
    scope = repo.resolve_scope(actor, settings)
    reading = scope
    if grievance_ref:
        reading = _narrow(scope, resolve_case(scope, settings, grievance_ref)["id"])
    oldest_first = filters.after is not None
    rows, unavailable = repo.load_events(
        actor, settings, reading, filters, limit=limit + 1, oldest_first=oldest_first
    )
    page = rows[:limit]
    return sc.TimelineResponse(
        generated_at=now,
        order="oldest_first" if oldest_first else "newest_first",
        events=[to_event(r) for r in page],
        next_cursor=encode_cursor(page[-1]) if page else None,
        has_more=len(rows) > limit,
        unavailable_sources=unavailable,
        scope_truncated=scope.truncated,
    )


HISTORY_LIMIT = 1000


def get_execution(
    actor: AuthenticatedCitizen, settings: Settings, reference: str
) -> sc.ExecutionResponse:
    now = datetime.now(UTC)
    scope = repo.resolve_scope(actor, settings)
    case = resolve_case(scope, settings, reference)
    rows, unavailable = repo.load_events(
        actor,
        settings,
        _narrow(scope, case["id"]),
        repo.EventFilter(),
        limit=HISTORY_LIMIT + 1,
        oldest_first=True,
    )
    with open_backend_service_transaction(settings) as conn:
        loaded = repo.load_execution(conn, case["id"])
    events = [to_event(r) for r in rows[:HISTORY_LIMIT]]
    tools = loaded.rows["tools"]
    tools_by_run: dict[str, list[str]] = defaultdict(list)
    for t in reversed(tools):
        tools_by_run[str(t["run_id"])].append(str(t["tool_name"]))
    traces = [_run_trace(r, tools_by_run[str(r["id"])]) for r in loaded.rows["runs"]]
    traces += [_job_trace(j) for j in loaded.rows["jobs"]]
    traces.sort(key=lambda t: t.started_at or datetime.min.replace(tzinfo=UTC), reverse=True)
    return sc.ExecutionResponse(
        generated_at=now,
        grievance_id=case["id"],
        tracking_ref=case["tracking_ref"],
        status=case["status"],
        policy_version=case["policy_version"],
        stages=[sc.ExecutionStage(**stage) for stage in build_stages(events)],
        traces=traces,
        receipts=[_receipt(t, tools) for t in tools],
        events=events,
        history_truncated=len(rows) > HISTORY_LIMIT,
        unavailable_sources=[*unavailable, *loaded.unavailable],
    )


def _duration_ms(start: datetime | None, end: datetime | None) -> int | None:
    a, b = aware(start), aware(end)
    return int((b - a).total_seconds() * 1000) if a and b and b >= a else None


def _run_trace(row: Row, tools: list[str]) -> sc.ExecutionTrace:
    return sc.ExecutionTrace(
        execution_id=str(row["id"]),
        kind="ai_run",
        grievance_id=_text(row["grievance_id"]),
        workflow_id=_text(row["workflow_run_id"]),
        department_name=_text(row["department_name"]),
        employee_name=_text(row["employee_name"]),
        event_type=f"agent.execution.{row['run_kind']}",
        tool_names=tools,
        started_at=row["started_at"],
        completed_at=row["completed_at"],
        duration_ms=row["duration_ms"]
        if row["duration_ms"] is not None
        else _duration_ms(row["started_at"], row["completed_at"]),
        result=str(row["status"]),
        retry_count=max(0, int(row["attempts"]) - 1),
        error_code=_text(row["error_code"]),
        error_detail=redact_text(str(row["error_detail"]), max_len=300)
        if row["error_detail"]
        else None,
        correlation_id=_text(row["correlation_id"]),
        authorization_context=f"Published employee revision {row['published_revision_number']}",
    )


def _job_trace(row: Row) -> sc.ExecutionTrace:
    return sc.ExecutionTrace(
        execution_id=str(row["id"]),
        kind="workflow_job",
        grievance_id=_text(row["grievance_id"]),
        workflow_id=_text(row["workflow_run_id"]),
        department_name=_text(row["department_name"]),
        employee_name=None,
        event_type=f"workflow_job.{row['job_type']}",
        tool_names=[],
        started_at=row["started_at"],
        completed_at=row["completed_at"],
        duration_ms=_duration_ms(row["started_at"], row["completed_at"]),
        result=str(row["status"]).lower(),
        retry_count=max(0, int(row["attempt_count"]) - 1),
        error_code=_text(row["last_error_code"]),
        error_detail=None,
        correlation_id=_text(row["correlation_id"]),
        authorization_context="Backend worker",
    )


def _receipt(row: Row, tools: list[Row]) -> sc.ToolReceipt:
    receipt = row["receipt_json"] if isinstance(row["receipt_json"], dict) else {}
    detail = receipt.get("error") or receipt.get("denial_reason") or receipt.get("detail")
    done = row["status"] in {"succeeded", "failed", "denied"}
    earlier = [
        f"{t['status']} at {t['created_at'].astimezone(UTC).isoformat(timespec='seconds')}"
        for t in tools
        if t["tool_name"] == row["tool_name"]
        and t["run_id"] == row["run_id"]
        and t["created_at"] < row["created_at"]
    ]
    return sc.ToolReceipt(
        tool_name=str(row["tool_name"]),
        call_id=str(row["call_id"]),
        execution_id=str(row["run_id"]),
        invoked_at=row["created_at"],
        result_at=row["updated_at"] if done else None,
        operation_category="read_only" if row["is_read_only"] else "state_changing",
        result_status=row["status"],
        error_detail=redact_text(str(detail), max_len=300)
        if detail and row["status"] != "succeeded"
        else None,
        retry_history=earlier,
        grievance_id=_text(row["grievance_id"]),
        workflow_id=_text(row["workflow_run_id"]),
        authorization_status="Denied by tool grant or policy"
        if row["status"] == "denied"
        else "Allowed by the published tool grant",
    )


# --- City --------------------------------------------------------------------------------------


def next_permitted_action(row: Row) -> str:
    if row["status"] in {"RESOLVED", "CLOSED"}:
        return "No operational action is pending."
    if row["pending_approvals"]:
        return "Decide the pending approval."
    if row["pending"]:
        return "Review the completion evidence."
    if row["status"] in {"SUBMITTED", "TRIAGE_PENDING"}:
        return "Confirm the category and department."
    if row["status"] == "NEEDS_CLARIFICATION":
        return "Wait for the citizen's clarification."
    if row["assignment_status"] in {None, "REJECTED", "EXPIRED", "CANCELLED"}:
        return "Assign an eligible contractor or field team."
    if row["assignment_status"] == "PENDING_CONFIRMATION":
        return "Wait for the contractor's reply."
    if row["assignment_status"] == "ACCEPTED":
        return "Wait for work to start."
    if row["assignment_status"] == "IN_PROGRESS":
        return "Track the work until evidence arrives."
    return "Record the resolution decision."


def get_city(actor: AuthenticatedCitizen, settings: Settings, limit: int) -> sc.CityResponse:
    now = datetime.now(UTC)
    scope = repo.resolve_scope(actor, settings)
    incidents, _, base, _ = _current(scope, settings, now)
    by_case: dict[str, list[sc.Incident]] = defaultdict(list)
    for i in incidents:
        if i.grievance_id and i.condition_active:
            by_case[i.grievance_id].append(i)
    with open_backend_service_transaction(settings) as conn:
        total, loaded = repo.load_city(conn, scope, limit)
        cases = loaded.rows["cases"]
        recent, missing = repo.load_recent_events_by_case(
            conn, [str(c["id"]) for c in cases], per_case=20
        )
    events: dict[str, list[sc.OperationsEvent]] = defaultdict(list)
    for row in recent:
        events[str(row["grievance_id"])].append(to_event(row))
    places = {str(p["grievance_id"]): p for p in loaded.rows["exact_locations"]}
    return sc.CityResponse(
        generated_at=now,
        total_in_scope=total,
        returned=len(cases),
        grievances=[
            _city_case(c, by_case[str(c["id"])], events[str(c["id"])], places.get(str(c["id"])))
            for c in cases
        ],
        unavailable_sources=[*base.unavailable, *loaded.unavailable, *missing],
        scope_truncated=scope.truncated,
    )


def _city_case(
    row: Row,
    incidents: list[sc.Incident],
    events: list[sc.OperationsEvent],
    place: Row | None = None,
) -> sc.CityGrievance:
    area = ", ".join(str(p) for p in (row["broad_locality"], row["broad_taluka"]) if p) or None
    contractor = None
    if row["contractor_name"] or row["work_order_id"]:
        visit = row["visit_date"]
        contractor = sc.CityContractor(
            name=str(row["contractor_name"] or "Not assigned"),
            organization=row["organization_name"],
            response=str(row["assignment_status"] or "NOT_REQUESTED"),
            work_order_id=_text(row["work_order_id"]),
            work_order_number=row["work_order_number"],
            work_order_status=row["work_order_status"],
            visit_date=visit.isoformat() if visit else None,
            resolution_deadline=row["resolution_deadline"],
        )
    from app.features.versioned_policy.evaluator import get_authoritative_protected_category_ids
    from app.services.policy_update_service import OPERATIONAL_CATEGORY_POLICY_OVERRIDES

    cat_id_upper = str(row.get("category_id") or "").strip().upper()
    _override = OPERATIONAL_CATEGORY_POLICY_OVERRIDES.get(cat_id_upper)
    _is_operational_unlocked = bool(
        _override and _override.get("sensitive") is False and _override.get("identity_hiding") is False
    )
    policy_protected = (
        False
        if _is_operational_unlocked
        else cat_id_upper in get_authoritative_protected_category_ids("V4")
    )
    protected = bool(row.get("is_sensitive") or row.get("identity_hiding") or policy_protected)
    worst = max(incidents, key=lambda i: _SEVERITY_SCORE[i.severity], default=None)
    return sc.CityGrievance(
        grievance_id=str(row["id"]),
        tracking_ref=row["tracking_ref"],
        title="Sensitive grievance"
        if protected
        else redact_text(str(row["title"]), max_len=120),
        category_id=row["category_id"],
        category_name=str(row["category_name"] or row["category_id"]),
        department_id=str(row["department_id"]),
        department_name=row["department_name"],
        priority=row["priority"],
        status=row["status"],
        is_sensitive=protected,
        area_label=None if protected else area,
        taluka=None if protected else row["broad_taluka"],
        policy_version=_text(row["policy_version"]),
        shared_incident_id=None if protected else _text(row["shared_incident_id"]),
        position=sc.CityPosition(
            latitude=place["latitude"],
            longitude=place["longitude"],
            accuracy_metres=place["accuracy_metres"],
        )
        if place and not protected
        else None,
        location_basis="confirmed_point"
        if place and not protected
        else "unavailable"
        if protected or not area
        else "assignment_location"
        if row["work_order_id"]
        else "area_only",
        sla_due_at=row["sla_due_at"],
        created_at=row["created_at"],
        updated_at=row["updated_at"],
        contractor=contractor,
        evidence=sc.CityEvidence(
            citizen_attachments=row["citizen_attachments"],
            completion_items=row["items"] or 0,
            pending_review=row["pending"] or 0,
            approved=row["approved"] or 0,
            rejected=row["rejected"] or 0,
            last_submitted_at=row["last_submitted_at"],
        ),
        pending_approvals=row["pending_approvals"],
        incident_severity=worst.severity if worst else None,
        incident_count=len(incidents),
        next_permitted_action=next_permitted_action(row),
        recent_events=events,
    )


# --- Cost counters -----------------------------------------------------------------------------


def get_costs(actor: AuthenticatedCitizen, settings: Settings, days: int) -> sc.CostResponse:
    """Recorded usage only. A price that no provider reported is left out, never estimated."""
    scope = repo.resolve_scope(actor, settings)
    if not scope.is_platform_admin:
        raise HTTPException(403, "Provider usage covers the whole platform. Ask an administrator.")
    now = datetime.now(UTC)
    start = (now - timedelta(days=days - 1)).replace(hour=0, minute=0, second=0, microsecond=0)
    with open_backend_service_transaction(settings) as conn:
        loaded = repo.load_costs(conn, start)
    items: list[sc.CostLine] = []
    for row in loaded.rows["ai_usage"]:
        name = str(row["provider_name"])
        limit = row["daily_request_limit"]
        items += [
            sc.CostLine(
                key=f"{name}:requests",
                label=f"{name.title()} requests",
                value=float(row["requests"]),
                unit="requests",
                limit=float(limit * days) if limit else None,
                note=(
                    f"{row['blocked']} blocked by the limit, {row['throttled']} slowed by the "
                    f"provider, {row['timeouts']} timed out."
                ),
            ),
            sc.CostLine(
                key=f"{name}:tokens",
                label=f"{name.title()} tokens",
                value=float(row["tokens"]),
                unit="tokens",
                note="Reserved before each request, then corrected. The provider's bill decides.",
            ),
        ]
    for row in loaded.rows["whatsapp_costs"]:
        priced = row["messages"] - row["unpriced"]
        items.append(
            sc.CostLine(
                key="whatsapp:usd",
                label="WhatsApp cost",
                value=float(row["actual_usd"]) if priced else None,
                unit="usd",
                note=f"{row['messages']} messages, {row['unpriced']} without a reported price. "
                f"{float(row['reserved_usd']):.2f} USD is reserved for messages in progress.",
            )
        )
    for row in loaded.rows["calls"]:
        items.append(
            sc.CostLine(
                key="voice:calls",
                label="Automated calls",
                value=float(row["calls"]),
                unit="calls",
                note="No call price is recorded, so no amount is shown.",
            )
        )
    return sc.CostResponse(
        generated_at=now,
        period_start=start,
        period_days=days,
        items=items,
        unavailable_sources=loaded.unavailable,
    )
