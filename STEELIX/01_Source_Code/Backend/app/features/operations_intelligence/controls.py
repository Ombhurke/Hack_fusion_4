"""Temporary, audited limits on a channel or on job concurrency.

A control always expires. It never touches credentials, limits, routing or safety rules, and it
is stored in the append-only event table, so its whole history stays visible.
"""

from __future__ import annotations

import logging
import uuid
from datetime import UTC, datetime, timedelta
from typing import Any

import psycopg
from fastapi import HTTPException

from app.core.auth import AuthenticatedCitizen
from app.core.config import Settings
from app.core.database import open_backend_service_transaction
from app.core.langfuse_tracing import redact_text
from app.features.audit.schemas import AuditEventInput
from app.features.audit.service import record_audit_event
from app.features.operations_intelligence import repository as repo
from app.features.operations_intelligence import schemas as sc
from app.features.operations_intelligence.detection import INCIDENT_NAMESPACE

logger = logging.getLogger("loksuno.operations_intelligence.controls")

APPLIED = "manager.control.applied"
LIFTED = "manager.control.lifted"
CHANNELS = ("EMAIL", "WHATSAPP", "VOICE")
AI_JOBS = "AI_JOBS"
POLICY_VERSION = "manager-controls-v1"


def _control_id(target: str) -> uuid.UUID:
    return uuid.uuid5(INCIDENT_NAMESPACE, f"control:{target}")


def fold(rows: list[dict[str, Any]], now: datetime) -> dict[str, sc.ActiveControl]:
    """The newest event of each target decides. An expired control is not active."""
    newest = {str(r["safe_payload"].get("target")): r for r in rows}
    active: dict[str, sc.ActiveControl] = {}
    for target, row in newest.items():
        payload = row["safe_payload"]
        if row["event_type"] != APPLIED:
            continue
        expires = datetime.fromisoformat(payload["expires_at"])
        if expires <= now:
            continue
        active[target] = sc.ActiveControl(
            target=target,  # type: ignore[arg-type]
            operation=payload["operation"],
            concurrency_limit=payload.get("concurrency_limit"),
            started_at=row["occurred_at"],
            expires_at=expires,
            reason=str(payload.get("note") or ""),
            audit_reference=payload.get("audit_reference"),
        )
    return active


def read_active(conn: psycopg.Connection[Any], now: datetime | None = None) -> dict[str, Any]:
    return fold(repo.load_manager_events(conn, "control"), now or datetime.now(UTC))


def read_active_controls_checked(
    settings: Settings,
) -> tuple[dict[str, sc.ActiveControl], bool]:
    """Read active controls and report whether safety state was actually readable.

    Returns `(controls_by_target, ok)`. When `database_url` is unset (offline pure tests),
    returns `({}, True)`. When a configured DB cannot be read, returns `({}, False)` so
    consequential dispatch callers MUST fail closed.
    """
    if not settings.database_url:
        return {}, True
    try:
        with open_backend_service_transaction(settings) as conn:
            return read_active(conn), True
    except Exception as exc:
        logger.warning("Manager controls could not be read (failing closed): %s", type(exc).__name__)
        return {}, False


def active_controls(settings: Settings) -> dict[str, sc.ActiveControl]:
    """Controls for callers inspecting active pauses/limits (check `is_channel_blocked` for dispatch)."""
    controls_map, _ok = read_active_controls_checked(settings)
    return controls_map


def is_channel_blocked(settings: Settings, channel: str) -> tuple[bool, str | None]:
    """Return `(blocked, reason_code)` for a communication channel.

    Fails closed (`CONTROLS_UNAVAILABLE`) if safety controls cannot be read from the DB.
    """
    controls_map, ok = read_active_controls_checked(settings)
    if not ok:
        return True, "CONTROLS_UNAVAILABLE"
    if channel in controls_map:
        return True, "CHANNEL_PAUSED"
    return False, None


def channel_paused(settings: Settings, channel: str) -> bool:
    blocked, _reason = is_channel_blocked(settings, channel)
    return blocked


def job_concurrency(settings: Settings, configured: int) -> int:
    """The configured limit, or a lower one while a control is active. Never higher."""
    control = active_controls(settings).get(AI_JOBS)
    limit = control.concurrency_limit if control else None
    return min(configured, limit) if limit else configured


def list_controls(actor: AuthenticatedCitizen, settings: Settings) -> sc.ControlListResponse:
    scope = repo.resolve_scope(actor, settings)
    now = datetime.now(UTC)
    with open_backend_service_transaction(settings) as conn:
        active = read_active(conn, now)
    return sc.ControlListResponse(
        generated_at=now,
        items=list(active.values()),
        may_change=scope.is_platform_admin,
        configured_concurrency=max(1, int(settings.workflow_worker_max_concurrency)),
    )


def change_control(
    actor: AuthenticatedCitizen,
    settings: Settings,
    request: sc.ControlRequest,
    *,
    is_platform_admin: bool,
    incident_id: str | None = None,
) -> sc.ControlResponse:
    """Apply or lift one control. Refused attempts are audited too."""
    now = datetime.now(UTC)
    reason = redact_text(request.reason, max_len=240)
    configured = max(1, int(settings.workflow_worker_max_concurrency))
    problem: tuple[int, str] | None = None
    if not is_platform_admin:
        problem = (403, "Only a platform administrator can pause a channel or change concurrency.")
    elif request.operation == "PAUSE_CHANNEL" and request.target not in CHANNELS:
        problem = (422, "Choose a channel to pause.")
    elif request.operation == "LOWER_CONCURRENCY":
        if request.target != AI_JOBS or request.concurrency_limit is None:
            problem = (422, "Choose a concurrency limit for AI jobs.")
        elif request.concurrency_limit >= configured:
            problem = (422, f"The limit must be below the configured value of {configured}.")

    expires = now + timedelta(minutes=request.minutes)
    applying = request.operation != "LIFT"
    with open_backend_service_transaction(settings, actor_user_id=actor.user_id) as conn:
        repo.lock_ledger(conn)
        if problem is None and not applying and request.target not in read_active(conn, now):
            problem = (409, "No control is active for this target.")
        reference = record_audit_event(
            conn,
            AuditEventInput(
                actor_user_id=actor.user_id,
                actor_kind="admin" if is_platform_admin else "officer",
                action=f"manager_control.{request.operation.lower()}",
                target_table="app.execution_events",
                target_id=str(_control_id(request.target)),
                policy_version=POLICY_VERSION,
                outcome="DENIED" if problem else "SUCCEEDED",
                safe_metadata={
                    "control_target": request.target,
                    "result": problem[1] if problem else "RECORDED",
                    "reason": reason,
                    "minutes": request.minutes if applying else None,
                    "concurrency_limit": request.concurrency_limit,
                    "incident_id": incident_id,
                },
            ),
        )
        audit_reference = str(reference) if reference else None
        if problem is None:
            repo.append_manager_event(
                conn,
                APPLIED if applying else LIFTED,
                _control_id(request.target),
                {
                    "operation": request.operation,
                    "target": request.target,
                    "concurrency_limit": request.concurrency_limit,
                    "expires_at": expires.isoformat() if applying else None,
                    "note": reason,
                    "outcome": "RECORDED",
                    "incident_id": incident_id,
                    "audit_reference": audit_reference,
                },
                actor_kind="admin",
                actor_id=str(actor.user_id),
            )
    if problem:
        raise HTTPException(*problem)
    return sc.ControlResponse(
        target=request.target,
        operation=request.operation,
        expires_at=expires if applying else None,
        audit_reference=audit_reference,
        message=(
            "The normal setting is back in force."
            if not applying
            else f"{request.target.replace('_', ' ').title()} is limited until "
            f"{expires.isoformat(timespec='minutes')}. It returns to normal by itself."
        ),
    )
