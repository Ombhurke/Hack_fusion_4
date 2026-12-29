"""Telemetry, receipt, and audit bridge integrating the 7 specialists onto existing V4.

IMPORTANT:
- Does NOT register `specialist-v1` as a competing V4 worker handler!
- Live durable execution remains owned exclusively by existing pinned V4 revisions:
    - `ai_support` (Sahayak)                -> `intake_agent`
    - `classify_and_route_grievance`        -> `policy_triage_agent`
    - `v4-a03-investigation-v1`             -> `case_memory_agent` + `incident_intelligence_agent`
                                               + `predictive_intelligence_agent`
    - `v4-a04-a05-plan-v1`                  -> incident/eligibility/task join
    - `v4-a07-dispatch-prep-v1` + lifecycle -> `action_coordination_agent`
    - evidence/consultation/decisions/A09   -> `evidence_verification_agent`
- Reuses `app.core.langfuse_tracing.observe_operation` (Langfuse + Arize + LangSmith fan-out,
  PII-safe, zero hidden chain-of-thought, fail-open).
"""

from __future__ import annotations

import uuid
from collections.abc import Iterator
from contextlib import contextmanager
from dataclasses import dataclass
from datetime import UTC, datetime
from typing import Any, Literal

from app.core.config import Settings
from app.core.langfuse_tracing import observe_operation
from app.features.audit.schemas import AuditEventInput, build_ai_system_audit_metadata
from app.features.specialists.registry import get_specialist_definition
from app.features.specialists.schemas import AiSystemAuditRecord, SpecialistId
from app.features.v4_runtime.runner import get_v4_worker_handler

SPECIALIST_GRAPH_REVISION = "specialist-v1"

# Authoritative mapping from each of the 7 specialists to its REAL live runtime owner.
SPECIALIST_RUNTIME_OWNERS: dict[SpecialistId, dict[str, str]] = {
    "intake_agent": {
        "entrypoint": "app.features.ai_support.langgraph_agent + catalog_grounding",
        "job_type": "sync_http_sahayak_turn",
        "pinned_revision": "sahayak-langgraph",
    },
    "policy_triage_agent": {
        "entrypoint": "app.features.department_ai.classification_service",
        "job_type": "classify_and_route_grievance",
        "pinned_revision": "dept-classifier-v1",
    },
    "case_memory_agent": {
        "entrypoint": "app.features.v4_investigation.service (_pg_history_reader) + historical_case_retrieval + scoped_memory_service",
        "job_type": "v4_durable_workflow_step",
        "pinned_revision": "v4-a03-investigation-v1",
    },
    "incident_intelligence_agent": {
        "entrypoint": "app.features.v4_investigation.service + app.features.v4_incidents.matching",
        "job_type": "v4_durable_workflow_step",
        "pinned_revision": "v4-a03-investigation-v1 / v4-a04-a05-plan-v1",
    },
    "predictive_intelligence_agent": {
        "entrypoint": "app.features.v4_investigation.service + app.features.sla.risk + app.features.sla_escalation.service",
        "job_type": "v4_durable_workflow_step / proactive_sweep",
        "pinned_revision": "v4-a03-investigation-v1",
    },
    "action_coordination_agent": {
        "entrypoint": "app.features.v4_investigation.service + app.features.v4_workspace.lifecycle_service + reply_lifecycle",
        "job_type": "v4_durable_workflow_step / mailbox_poll",
        "pinned_revision": "v4-a07-dispatch-prep-v1",
    },
    "evidence_verification_agent": {
        "entrypoint": "app.features.v4_workspace.evidence_verification + consultation_lifecycle + app.features.v4_decisions + app.services.v4_dispute_reopen",
        "job_type": "v4_scheduled_wake / officer_review_api",
        "pinned_revision": "v4-b05-consultation-wait-v1",
    },
}


def assert_parallel_controller_disabled() -> None:
    """Guarantee `specialist-v1` is never registered as a competing V4 worker handler."""
    if get_v4_worker_handler(SPECIALIST_GRAPH_REVISION) is not None:
        raise RuntimeError(
            "Parallel controller 'specialist-v1' must NOT be registered in v4_runtime; "
            "reuse the existing pinned V4 revisions."
        )


def build_specialist_handoff_receipt(
    *,
    specialist_id: SpecialistId,
    case_id: str,
    department_id: str,
    epoch: int = 1,
    version: int = 1,
    specialist_revision: str = "v1",
    idempotency_key: str | None = None,
    status: str = "COMPLETED",
    model: str = "deterministic-policy-v1",
    confidence: float | None = None,
    summary: str,
    policy_gate: str | None = None,
    tools_invoked: list[str] | tuple[str, ...] = (),
    source_ids: list[str] | tuple[str, ...] = (),
    retrieval_mode: str | None = None,
    fallback_mode: str | None = None,
    alert_dedup_key: str | None = None,
    trace_delivered: bool | None = None,
    timestamp: datetime | None = None,
) -> dict[str, Any]:
    """Build an honest, PII-safe specialist handoff receipt from actual execution outcomes.

    Never invents confidence for deterministic steps (`confidence=None` stays `None`).
    Never claims trace delivery unless the active tracing client actually returned a handle.
    """
    defn = get_specialist_definition(specialist_id)
    ts = timestamp or datetime.now(UTC)
    idem = idempotency_key or f"{specialist_id}:{case_id}:e{epoch}:v{version}:{specialist_revision}"
    receipt: dict[str, Any] = {
        "receipt_id": f"rcpt-{specialist_id}-{uuid.uuid4().hex[:10]}",
        "idempotency_key": idem,
        "specialist_id": specialist_id,
        "specialist_role": defn.display_name,
        "specialist_revision": specialist_revision,
        "capability_code": defn.capability_code,
        "station_id": defn.station_id,
        "case_id": str(case_id),
        "department_id": str(department_id),
        "epoch": int(epoch),
        "version": int(version),
        "status": str(status),
        "actor": "AI_SYSTEM",
        "model": str(model)[:120],
        "confidence": (
            round(max(0.0, min(1.0, float(confidence))), 3)
            if confidence is not None
            else None
        ),
        "timestamp": ts.isoformat(),
        "summary": " ".join(str(summary or "").split())[:300],
        "policy_gate": policy_gate,
        "tools_invoked": [str(t)[:80] for t in list(tools_invoked)[:10]],
        "source_ids": [str(s)[:80] for s in list(source_ids)[:12]],
        "memory_scope": defn.memory_scope,
    }
    if retrieval_mode is not None:
        receipt["retrieval_mode"] = retrieval_mode
    if fallback_mode is not None:
        receipt["fallback_mode"] = fallback_mode
    if alert_dedup_key is not None:
        receipt["alert_dedup_key"] = alert_dedup_key
    if trace_delivered is not None:
        receipt["trace_delivered"] = bool(trace_delivered)
    return receipt


AuditPersistStatus = Literal["persisted", "deduplicated", "unavailable", "failed"]


@dataclass(frozen=True)
class AuditPersistResult:
    """Honest outcome of persisting a restricted-worker `AI_SYSTEM` audit event."""

    event_id: uuid.UUID | None
    status: AuditPersistStatus
    error_code: str | None = None


def persist_specialist_audit_event(
    conn: Any,
    *,
    grievance_uuid: uuid.UUID | None,
    receipt: dict[str, Any],
    target_table: str = "app.v4_workflow_threads",
    target_id: str,
    fallback_settings: Any | None = None,
) -> AuditPersistResult:
    """Persist a worker `AI_SYSTEM` receipt via `app.append_system_audit_event`.

    Never impersonates a human user, never relaxes RLS, and NEVER swallows failure as success.
    Uses a savepoint so missing migration (`42883`) reports `status='unavailable'` honestly.
    If the passed transaction hits a transient `OperationalError`/`InterfaceError` and
    `fallback_settings` is supplied, retries once on a fresh service connection.
    """
    import logging as _logging

    _log = _logging.getLogger("loksuno.specialists.audit")
    meta = build_ai_system_audit_metadata(
        model=str(receipt.get("model") or "deterministic-policy-v1"),
        confidence=receipt.get("confidence"),
        reasoning=str(receipt.get("summary") or ""),
        specialist_id=str(receipt["specialist_id"]),
        specialist_role=str(receipt.get("specialist_role") or ""),
        case_id=str(receipt.get("case_id") or ""),
        department_id=str(receipt.get("department_id") or ""),
        version=int(receipt.get("version") or 1),
        epoch=int(receipt.get("epoch") or 1),
        specialist_revision=str(receipt.get("specialist_revision") or "v1"),
        idempotency_key=str(receipt.get("idempotency_key") or ""),
        policy_rule=str(receipt.get("policy_gate") or ""),
        source_ids=list(receipt.get("source_ids") or ()),
        tool_calls=list(receipt.get("tools_invoked") or ()),
    )
    event = AuditEventInput(
        grievance_id=grievance_uuid,
        actor_user_id=None,
        actor_kind="system",
        action=f"specialist.{receipt['specialist_id']}",
        target_table=target_table,
        target_id=target_id,
        policy_version=str(receipt.get("specialist_revision") or "v1"),
        outcome=(
            "FAILED"
            if str(receipt.get("status") or "").upper() == "FAILED"
            else ("DENIED" if str(receipt.get("status") or "").upper() == "BLOCKED" else "SUCCEEDED")
        ),
        safe_metadata=meta,
    )
    import json as _json

    sp_name = "sp_sys_audit_ev"
    try:
        conn.execute(f"SAVEPOINT {sp_name}")
        row = conn.execute(
            """
            SELECT event_id, was_inserted
            FROM app.append_system_audit_event(
                %s::uuid,
                %s::text,
                %s::text,
                %s::text,
                %s::text,
                %s::text,
                %s::text,
                %s::jsonb
            )
            """,
            (
                str(event.grievance_id) if event.grievance_id else None,
                event.actor_kind,
                event.action,
                event.target_table,
                event.target_id,
                event.policy_version,
                event.outcome,
                _json.dumps(event.safe_metadata),
            ),
        ).fetchone()
        conn.execute(f"RELEASE SAVEPOINT {sp_name}")
        if row is None or row[0] is None:
            return AuditPersistResult(event_id=None, status="failed", error_code="EMPTY_RPC_ROW")
        ev_id = row[0] if isinstance(row[0], uuid.UUID) else uuid.UUID(str(row[0]))
        was_inserted = bool(row[1]) if len(row) > 1 else True
        return AuditPersistResult(
            event_id=ev_id,
            status="persisted" if was_inserted else "deduplicated",
        )
    except Exception as exc:
        try:
            conn.execute(f"ROLLBACK TO SAVEPOINT {sp_name}")
            conn.execute(f"RELEASE SAVEPOINT {sp_name}")
        except Exception:
            pass
        sqlstate = getattr(exc, "sqlstate", None)
        _log.warning(
            "AI_SYSTEM audit persist failed specialist=%s target=%s err=%s sqlstate=%s msg=%s",
            receipt.get("specialist_id"),
            target_id,
            type(exc).__name__,
            sqlstate,
            str(exc)[:200],
        )
        if sqlstate == "42883" or "append_system_audit_event" in str(exc) and "does not exist" in str(exc):
            return AuditPersistResult(
                event_id=None,
                status="unavailable",
                error_code="SYSTEM_AUDIT_RPC_MISSING",
            )
        if fallback_settings is not None and type(exc).__name__ in {"OperationalError", "InterfaceError"}:
            try:
                from app.core.database import open_backend_service_transaction

                with open_backend_service_transaction(fallback_settings) as fresh_conn:
                    f_row = fresh_conn.execute(
                        """
                        SELECT event_id, was_inserted
                        FROM app.append_system_audit_event(
                            %s::uuid, %s::text, %s::text, %s::text,
                            %s::text, %s::text, %s::text, %s::jsonb
                        )
                        """,
                        (
                            str(event.grievance_id) if event.grievance_id else None,
                            event.actor_kind,
                            event.action,
                            event.target_table,
                            event.target_id,
                            event.policy_version,
                            event.outcome,
                            _json.dumps(event.safe_metadata),
                        ),
                    ).fetchone()
                    if f_row and f_row[0]:
                        ev_id = f_row[0] if isinstance(f_row[0], uuid.UUID) else uuid.UUID(str(f_row[0]))
                        return AuditPersistResult(
                            event_id=ev_id,
                            status="persisted" if bool(f_row[1]) else "deduplicated",
                        )
            except Exception as retry_exc:
                _log.warning(
                    "AI_SYSTEM audit fresh-conn retry failed specialist=%s err=%s msg=%s",
                    receipt.get("specialist_id"),
                    type(retry_exc).__name__,
                    str(retry_exc)[:200],
                )
        return AuditPersistResult(
            event_id=None,
            status="failed",
            error_code=str(sqlstate or type(exc).__name__)[:64],
        )


def ai_system_audit_to_event_input(
    audit: AiSystemAuditRecord,
    *,
    grievance_id: uuid.UUID | None = None,
    case_id: str | None = None,
    department_id: str | None = None,
    version: int | None = None,
    target_table: str = "app.v4_workflow_threads",
    target_id: str,
) -> AuditEventInput:
    """Convert an `AI_SYSTEM` record into DB-safe `AuditEventInput` preserving PG CHECK constraints."""
    defn = get_specialist_definition(audit.specialist_id)
    meta = build_ai_system_audit_metadata(
        model=audit.model,
        confidence=audit.confidence,
        reasoning=audit.reasoning,
        specialist_id=audit.specialist_id,
        specialist_role=defn.display_name,
        case_id=case_id,
        department_id=department_id,
        version=version,
        policy_rule=audit.policy_rule,
        source_ids=audit.source_ids,
        tool_calls=audit.tool_calls,
        timestamp=audit.timestamp,
    )
    return AuditEventInput(
        grievance_id=grievance_id,
        actor_user_id=None,
        actor_kind=audit.db_actor_kind,
        action=f"specialist.{audit.specialist_id}",
        target_table=target_table,
        target_id=target_id,
        policy_version=SPECIALIST_GRAPH_REVISION,
        outcome="SUCCEEDED",
        safe_metadata=meta,
    )


@contextmanager
def observe_specialist_step(
    specialist_id: SpecialistId,
    *,
    case_id: str,
    department_id: str,
    settings: Settings | None = None,
    extra_metadata: dict[str, Any] | None = None,
) -> Iterator[Any]:
    """Fan out a PII-safe span via existing Langfuse/Arize/LangSmith `observe_operation`."""
    defn = get_specialist_definition(specialist_id)
    meta = {
        "actor": "AI_SYSTEM",
        "specialist_id": specialist_id,
        "specialist_role": defn.display_name,
        "capability_code": defn.capability_code,
        "memory_scope": defn.memory_scope,
        "department_id": department_id,
    }
    if extra_metadata:
        meta.update(extra_metadata)
    with observe_operation(
        name=f"specialist.{specialist_id}",
        as_type="agent",
        input={"case_id": case_id, "department_id": department_id},
        metadata=meta,
        settings=settings,
    ) as obs:
        yield obs
