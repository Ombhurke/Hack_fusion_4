"""Proposed changes to a department's AI employee.

A department administrator proposes, a platform administrator decides. Approval and rollback go
through the existing draft and publish service, which validates and versions them. A proposal only
stores the wish and the decision, never a second copy of the live configuration.
"""

from __future__ import annotations

import uuid
from datetime import UTC, datetime
from typing import Any

from fastapi import HTTPException
from pydantic import ValidationError

from app.core.auth import AuthenticatedCitizen
from app.core.config import Settings
from app.core.database import open_backend_service_transaction
from app.core.langfuse_tracing import redact_text
from app.features.audit.schemas import AuditEventInput
from app.features.audit.service import record_audit_event
from app.features.department_ai.schemas import (
    ConnectorBindingInput,
    DepartmentAgentRecord,
    DepartmentEmployeeDraftInput,
    PublishEmployeeRequest,
    ToolGrantInput,
)
from app.features.department_ai.service import DepartmentAiService
from app.features.department_ai.validators import validate_model_selection
from app.features.operations_intelligence import repository as repo
from app.features.operations_intelligence import schemas as sc

CREATED = "manager.config_proposal.created"
APPROVED = "manager.config_proposal.approved"
REJECTED = "manager.config_proposal.rejected"
FAILED = "manager.config_proposal.failed"
ROLLED_BACK = "manager.config_proposal.rolled_back"
POLICY_VERSION = "manager-config-v1"
_STATUS = {
    CREATED: "PENDING",
    APPROVED: "APPROVED",
    REJECTED: "REJECTED",
    FAILED: "FAILED",
    ROLLED_BACK: "ROLLED_BACK",
}

_EMPLOYEE_SQL = """
    SELECT a.department_id::text, d.department_name, a.employee_name, a.model_provider,
           a.model_name, a.instructions, a.operational_limits, a.draft_version,
           r.revision_number AS published_revision,
           ARRAY(SELECT t.tool_name FROM app.agent_tool_grants t
                 WHERE t.department_agent_id = a.id ORDER BY t.tool_name) AS tools
    FROM app.department_agents a
    JOIN app.departments d ON d.id = a.department_id
    LEFT JOIN app.department_agent_revisions r ON r.id = a.active_published_revision_id
    WHERE a.department_id = ANY(%s::uuid[])
    ORDER BY d.department_name"""


def _employees(conn: Any, department_ids: list[str]) -> list[sc.ConfigEmployee]:
    rows = conn.execute(_EMPLOYEE_SQL, (department_ids,)).fetchall()
    return [
        sc.ConfigEmployee(
            department_id=r[0],
            department_name=r[1],
            employee_name=r[2],
            model_provider=r[3],
            model_name=r[4],
            instructions=r[5],
            limits={k: int(v) for k, v in (r[6] or {}).items() if isinstance(v, int)},
            draft_version=int(r[7]),
            published_revision=int(r[8]) if r[8] is not None else None,
            tools=list(r[9] or []),
        )
        for r in rows
    ]


def differences(current: sc.ConfigEmployee, changes: sc.ConfigChanges) -> list[sc.ConfigDiff]:
    """Only real changes, in the words of the settings page."""
    diffs: list[sc.ConfigDiff] = []

    def add(name: str, before: Any, after: Any) -> None:
        if after is not None and str(before) != str(after):
            diffs.append(sc.ConfigDiff(field=name, before=str(before), after=str(after)))

    add("model_provider", current.model_provider, changes.model_provider)
    add("model_name", current.model_name, changes.model_name)
    add("instructions", current.instructions, changes.instructions)
    for name, value in (changes.limits.model_dump() if changes.limits else {}).items():
        add(name, current.limits.get(name, "default"), value)
    for tool in changes.remove_tools:
        if tool in current.tools:
            diffs.append(sc.ConfigDiff(field=f"tool:{tool}", before="allowed", after="removed"))
    return diffs


def fold(rows: list[dict[str, Any]]) -> dict[str, dict[str, Any]]:
    state: dict[str, dict[str, Any]] = {}
    for row in rows:
        key, payload = str(row["correlation_id"]), row["safe_payload"]
        if row["event_type"] == CREATED:
            state[key] = {**payload, "proposed_at": row["occurred_at"], "status": "PENDING"}
        elif key in state:
            state[key] |= {
                "status": _STATUS[row["event_type"]],
                "decided_at": row["occurred_at"],
                "decision_note": payload.get("note"),
                "audit_reference": payload.get("audit_reference"),
            }
            if payload.get("published_revision") is not None:
                state[key]["published_revision"] = payload["published_revision"]
    return state


def _view(key: str, item: dict[str, Any], names: dict[str, str]) -> sc.ConfigProposal:
    return sc.ConfigProposal(
        proposal_id=uuid.UUID(key),
        department_id=item["department_id"],
        department_name=names.get(item["department_id"]),
        status=item["status"],
        reason=item["note"],
        differences=[sc.ConfigDiff(**d) for d in item["differences"]],
        base_draft_version=item["base_draft_version"],
        previous_revision=item["previous_revision"],
        published_revision=item.get("published_revision"),
        proposed_at=item["proposed_at"],
        decided_at=item.get("decided_at"),
        decision_note=item.get("decision_note"),
        audit_reference=item.get("audit_reference"),
    )


def list_proposals(
    actor: AuthenticatedCitizen, settings: Settings
) -> sc.ConfigProposalListResponse:
    scope = repo.resolve_scope(actor, settings)
    may_propose = scope.is_platform_admin or scope.is_department_admin
    with open_backend_service_transaction(settings) as conn:
        employees = _employees(conn, list(scope.department_ids)) if may_propose else []
        state = fold(repo.load_manager_events(conn, "config_proposal"))
    names = {e.department_id: e.department_name for e in employees}
    items = [
        _view(key, item, names)
        for key, item in state.items()
        if item["department_id"] in scope.department_ids and may_propose
    ]
    items.sort(key=lambda p: (p.status != "PENDING", -p.proposed_at.timestamp()))
    return sc.ConfigProposalListResponse(
        generated_at=datetime.now(UTC),
        items=items[:100],
        employees=employees,
        may_propose=may_propose,
        may_decide=scope.is_platform_admin,
    )


def _audit(
    conn: Any,
    actor: AuthenticatedCitizen,
    action: str,
    target: str,
    outcome: Any,
    metadata: dict[str, Any],
) -> str | None:
    reference = record_audit_event(
        conn,
        AuditEventInput(
            actor_user_id=actor.user_id,
            actor_kind="admin",
            action=f"manager_config.{action}",
            target_table="app.department_agents",
            target_id=target,
            policy_version=POLICY_VERSION,
            outcome=outcome,
            safe_metadata=metadata,
        ),
    )
    return str(reference) if reference else None


def propose(
    actor: AuthenticatedCitizen, settings: Settings, request: sc.ConfigProposalRequest
) -> sc.ConfigProposal:
    scope = repo.resolve_scope(actor, settings)
    department = str(request.department_id)
    if department not in scope.department_ids:
        raise HTTPException(404, "Department not found.")
    if not (scope.is_platform_admin or scope.is_department_admin):
        raise HTTPException(403, "Only an administrator can propose a configuration change.")
    note = redact_text(request.reason, max_len=500)
    proposal_id = uuid.uuid4()
    with open_backend_service_transaction(settings, actor_user_id=actor.user_id) as conn:
        repo.lock_ledger(conn)
        current = next(iter(_employees(conn, [department])), None)
        if current is None:
            raise HTTPException(409, "This department has no AI employee yet.")
        unknown = set(request.changes.remove_tools) - set(current.tools)
        if unknown:
            raise HTTPException(422, "A tool in this proposal is not in use.")
        provider = request.changes.model_provider or current.model_provider
        model = request.changes.model_name or current.model_name
        if request.changes.model_provider or request.changes.model_name:
            faults = [
                i.message
                for i in validate_model_selection(provider, model)  # type: ignore[arg-type]
                if i.severity == "error"
            ]
            if faults:
                raise HTTPException(422, faults[0])
        diffs = differences(current, request.changes)
        if not diffs:
            raise HTTPException(422, "This proposal changes nothing.")
        reference = _audit(
            conn,
            actor,
            "proposed",
            department,
            "SUCCEEDED",
            {"proposal_id": str(proposal_id), "fields": [d.field for d in diffs], "reason": note},
        )
        payload = {
            "department_id": department,
            "note": note,
            "outcome": "PENDING",
            "changes": request.changes.model_dump(mode="json", exclude_none=True),
            "differences": [d.model_dump() for d in diffs],
            "base_draft_version": current.draft_version,
            "previous_revision": current.published_revision,
            "audit_reference": reference,
        }
        at = repo.append_manager_event(
            conn, CREATED, proposal_id, payload, actor_kind="admin", actor_id=str(actor.user_id)
        )
    return _view(
        str(proposal_id),
        {**payload, "proposed_at": at, "status": "PENDING"},
        {department: current.department_name},
    )


def draft_from(record: DepartmentAgentRecord) -> dict[str, Any]:
    """The saved settings of an employee, in the form that the existing service accepts."""
    data = record.model_dump(include=set(DepartmentEmployeeDraftInput.model_fields))
    data["tool_grants"] = [
        ToolGrantInput(**g.model_dump(include=set(ToolGrantInput.model_fields)))
        for g in record.tool_grants
    ]
    data["connector_bindings"] = [
        ConnectorBindingInput(**c.model_dump(include=set(ConnectorBindingInput.model_fields)))
        for c in record.connector_bindings
    ]
    return data


def apply_changes(
    record: DepartmentAgentRecord, changes: sc.ConfigChanges, expected_version: int
) -> DepartmentEmployeeDraftInput:
    data = draft_from(record)
    for name in ("model_provider", "model_name", "instructions"):
        if (value := getattr(changes, name)) is not None:
            data[name] = value
    if changes.limits:
        limits = record.operational_limits.model_dump()
        data["operational_limits"] = limits | changes.limits.model_dump(exclude_none=True)
    data["tool_grants"] = [
        g for g in data["tool_grants"] if g.tool_name not in changes.remove_tools
    ]
    return DepartmentEmployeeDraftInput(**data | {"expected_draft_version": expected_version})


_RESTORED = (
    "employee_name",
    "purpose",
    "instructions",
    "model_provider",
    "model_name",
    "temperature",
    "scope_mode",
    "jurisdiction_ids",
    "enabled_capabilities",
    "operational_limits",
    "escalation_policy",
)


def restore_snapshot(
    record: DepartmentAgentRecord, snapshot: dict[str, Any]
) -> DepartmentEmployeeDraftInput:
    data = draft_from(record) | {k: snapshot[k] for k in _RESTORED if k in snapshot}
    data["tool_grants"] = [
        ToolGrantInput(**{k: v for k, v in g.items() if k in ToolGrantInput.model_fields})
        for g in snapshot.get("tool_grants", [])
    ]
    return DepartmentEmployeeDraftInput(**data | {"expected_draft_version": record.draft_version})


def decide(
    actor: AuthenticatedCitizen,
    settings: Settings,
    service: DepartmentAiService,
    proposal_id: uuid.UUID,
    request: sc.ConfigDecisionRequest,
) -> sc.ConfigProposal:
    scope = repo.resolve_scope(actor, settings)
    note = redact_text(request.reason, max_len=240)
    rollback = request.decision == "rollback"
    with open_backend_service_transaction(settings) as conn:
        rows = repo.load_manager_events(conn, "config_proposal", correlation_id=proposal_id)
    item = fold(rows).get(str(proposal_id))
    if item is None or item["department_id"] not in scope.department_ids:
        raise HTTPException(404, "Proposal not found.")
    department = uuid.UUID(item["department_id"])

    def record(event: str, outcome: Any, extra: dict[str, Any]) -> tuple[datetime, str | None]:
        with open_backend_service_transaction(settings, actor_user_id=actor.user_id) as conn:
            repo.lock_ledger(conn)
            reference = _audit(
                conn,
                actor,
                request.decision,
                str(department),
                outcome,
                {"proposal_id": str(proposal_id), "reason": note} | extra,
            )
            payload = {
                "department_id": str(department),
                "note": note,
                "outcome": _STATUS.get(event, "DENIED"),
                "audit_reference": reference,
            } | extra
            if not event:
                return datetime.now(UTC), reference
            at = repo.append_manager_event(
                conn, event, proposal_id, payload, actor_kind="admin", actor_id=str(actor.user_id)
            )
            return at, reference

    if not scope.is_platform_admin:
        record("", "DENIED", {})
        raise HTTPException(403, "Only a platform administrator can decide a proposal.")
    expected = "APPROVED" if rollback else "PENDING"
    if item["status"] != expected:
        raise HTTPException(409, f"This proposal is {item['status'].lower().replace('_', ' ')}.")
    if request.decision == "reject":
        at, reference = record(REJECTED, "SUCCEEDED", {})
        item |= {"status": "REJECTED"}
    else:
        try:
            employee = service.get_employee_by_department(actor, department)
            if rollback:
                # Another publication since then must not be undone by accident.
                live = employee.active_published_revision
                if live is None or live.revision_number != item.get("published_revision"):
                    raise HTTPException(409, "A newer version is published. Roll that back first.")
                earlier = next(
                    (
                        r
                        for r in service.list_revisions(actor, department)
                        if r.revision_number == item["previous_revision"]
                    ),
                    None,
                )
                if earlier is None:
                    raise HTTPException(409, "There is no earlier published version.")
                draft = restore_snapshot(employee, earlier.config_snapshot)
            else:
                draft = apply_changes(
                    employee, sc.ConfigChanges(**item["changes"]), item["base_draft_version"]
                )
            saved = service.save_employee_draft(actor, department, draft)
            verb = "Rollback of" if rollback else "Approved"
            published = service.publish_employee(
                actor,
                department,
                PublishEmployeeRequest(
                    publish_note=f"{verb} proposal {str(proposal_id)[:8]}: {note}"[:500],
                    expected_draft_version=saved.draft_version,
                ),
            )
        except (HTTPException, ValidationError) as exc:
            code = exc.status_code if isinstance(exc, HTTPException) else 422
            if rollback or code == 409:
                # The proposal stays as it is, so a person can look and try again.
                record("", "FAILED", {"result": f"HTTP {code}"})
            else:
                record(FAILED, "FAILED", {"result": f"HTTP {code}"})
            if isinstance(exc, HTTPException):
                raise
            raise HTTPException(422, "The proposed settings are not valid.") from exc
        revision = published.published_revision.revision_number
        event = ROLLED_BACK if rollback else APPROVED
        at, reference = record(event, "SUCCEEDED", {"published_revision": revision})
        item |= {"status": _STATUS[event], "published_revision": revision}
    item |= {"decided_at": at, "decision_note": note, "audit_reference": reference}
    with open_backend_service_transaction(settings) as conn:
        names = {e.department_id: e.department_name for e in _employees(conn, [str(department)])}
    return _view(str(proposal_id), item, names)
