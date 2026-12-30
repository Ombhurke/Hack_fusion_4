"""Transactional domain-event outbox emitter & publisher for `app.outbox_events`.

Uses ONLY the verified live `app.outbox_events` columns (zero invented columns):
`id, aggregate_type, aggregate_id, event_type, schema_version, correlation_id,
actor_kind, actor_id, safe_payload (jsonb), idempotency_key, delivery_status,
published_at, created_at`.

Lifecycle & concurrency safety (F10-06 lock hygiene):
  1. Claim phase (short TX, `FOR UPDATE SKIP LOCKED`):
     Selects `PENDING` rows whose `_next_retry_at` and `_lease_until` are absent or elapsed,
     stamps `_lease_owner`, `_lease_until`, and increments `_publish_attempts` inside
     `safe_payload`, then commits BEFORE releasing the DB lock.
     If a worker crashes mid-flight, another worker reclaims once `_lease_until` elapses.
  2. Dispatch phase (OUTSIDE any DB lock):
     Sends a minimal, PII-free, HMAC-SHA256-signed trigger (`X-LokSuno-Signature`) to n8n.
     n8n then pulls authorized recipients from `/internal/communications/resolve-dispatch`.
  3. Finalize phase (short TX, fenced by `safe_payload->>'_lease_owner' = worker_id`):
     - Success -> `delivery_status='PUBLISHED'`, `published_at=now()`, clears lease fields.
     - Retryable failure (`attempts < max_attempts`) -> `delivery_status='PENDING'`, clears
       lease, schedules `_next_retry_at` with exponential backoff (`min(3600, 2**n * 30)` s).
     - Permanent failure or exhausted retries -> `delivery_status='FAILED'`, clears lease,
       persists redacted `_last_error`.
"""

from __future__ import annotations

import json
import logging
import os
import socket
import uuid
from dataclasses import dataclass
from datetime import UTC, datetime, timedelta
from typing import Any

import psycopg
from psycopg import errors

from app.core.config import Settings
from app.core.database import open_backend_service_transaction
from app.features.ai_case.guardrails import redact_secrets
from app.features.communications.n8n_client import N8nDispatchError, N8nWebhookClient

logger = logging.getLogger("loksuno.outbox_publisher")

CANONICAL_DOMAIN_EVENTS = frozenset(
    {
        "grievance.submitted",
        "grievance.assigned",
        "grievance.reassigned",
        "grievance.status_changed",
        "grievance.resolved",
        "grievance.disputed",
        "staff.assignment_changed",
        "field.delegation_created",
        "field.visit_scheduled",
        "contractor.assigned",
        "contractor.acknowledged",
        "contractor.decided",
        "work_order.status_changed",
        "sla.warning",
        "sla.escalated",
    }
)

_FORBIDDEN_PAYLOAD_KEYS = frozenset(
    {
        "email",
        "recipient_email",
        "phone",
        "phone_e164",
        "whatsapp_e164",
        "raw_complaint_text",
        "reporter_display_name",
        "reporter_contact_hint",
        "password",
        "token",
        "secret",
        "api_key",
    }
)


@dataclass(frozen=True)
class ClaimedOutboxEvent:
    id: uuid.UUID
    aggregate_type: str
    aggregate_id: uuid.UUID
    event_type: str
    correlation_id: uuid.UUID
    idempotency_key: str
    safe_payload: dict[str, Any]
    attempt_count: int
    lease_owner: str


def _sanitize_trigger_payload(payload: dict[str, Any] | None) -> dict[str, Any]:
    """Reject any forbidden PII or secret keys before writing or dispatching outbox triggers."""
    clean: dict[str, Any] = {}
    for key, value in (payload or {}).items():
        if str(key).lower() in _FORBIDDEN_PAYLOAD_KEYS:
            raise ValueError(f"Outbox safe_payload must not contain sensitive key '{key}'.")
        clean[str(key)] = value
    return clean


def _compute_backoff_seconds(attempts: int, *, base_seconds: int = 30) -> int:
    return min(3600, max(base_seconds, (2 ** max(1, attempts)) * base_seconds // 2))


def emit_domain_event_in_tx(
    conn: psycopg.Connection[Any],
    *,
    aggregate_type: str,
    aggregate_id: uuid.UUID,
    event_type: str,
    correlation_id: uuid.UUID,
    idempotency_key: str,
    actor_kind: str = "system",
    actor_id: str = "backend",
    safe_payload: dict[str, Any] | None = None,
) -> uuid.UUID | None:
    """Persist a committed domain event in `app.outbox_events` inside caller's transaction."""
    cleaned = _sanitize_trigger_payload(safe_payload)
    row = conn.execute(
        """
        INSERT INTO app.outbox_events (
            aggregate_type, aggregate_id, event_type, schema_version,
            correlation_id, actor_kind, actor_id, safe_payload,
            idempotency_key, delivery_status
        )
        VALUES (%s, %s, %s, 1, %s, %s, %s, %s::jsonb, %s, 'PENDING')
        ON CONFLICT (idempotency_key) DO NOTHING
        RETURNING id
        """,
        (
            aggregate_type[:64],
            aggregate_id,
            event_type[:128],
            correlation_id,
            actor_kind,
            actor_id[:128],
            json.dumps(cleaned),
            idempotency_key.strip()[:160],
        ),
    ).fetchone()
    return row[0] if row is not None else None


def try_emit_domain_event_in_tx(
    conn: Any,
    *,
    aggregate_type: str,
    aggregate_id: uuid.UUID,
    event_type: str,
    correlation_id: uuid.UUID | None,
    idempotency_key: str,
    actor_kind: str = "system",
    actor_id: str = "backend",
    safe_payload: dict[str, Any] | None = None,
) -> uuid.UUID | None:
    """Emit a PII-free domain event inside the caller's DB transaction via SECURITY DEFINER RPC.

    Uses a SAVEPOINT when running on a real psycopg connection so unmigrated environments
    do not abort business writes, while real DB transactions commit/rollback atomically.
    """
    cleaned = _sanitize_trigger_payload(safe_payload)
    if not isinstance(conn, psycopg.Connection):
        return None
    corr = correlation_id or uuid.uuid5(uuid.NAMESPACE_URL, f"loksuno-corr:{idempotency_key}")
    normalized_actor = (
        actor_kind
        if actor_kind in {"citizen", "officer", "supervisor", "agent", "system"}
        else "system"
    )
    sp = "sp_emit_outbox_event"
    try:
        with conn.cursor() as cur:
            cur.execute(f"SAVEPOINT {sp}")
            row = cur.execute(
                """
                SELECT app.emit_outbox_event_secure(
                    %s, %s, %s, %s, %s, %s, %s::jsonb, %s
                )
                """,
                (
                    aggregate_type[:64],
                    aggregate_id,
                    event_type[:128],
                    corr,
                    normalized_actor,
                    str(actor_id)[:128],
                    json.dumps(cleaned),
                    idempotency_key.strip()[:160],
                ),
            ).fetchone()
            cur.execute(f"RELEASE SAVEPOINT {sp}")
            return row[0] if row is not None else None
    except errors.UndefinedFunction, errors.UndefinedTable, errors.InsufficientPrivilege:
        with conn.cursor() as cur:
            cur.execute(f"ROLLBACK TO SAVEPOINT {sp}")
        logger.warning("outbox_rpc_unavailable event_type=%s", event_type)
        return None


class OutboxEventPublisher:
    """Lease-fenced publisher draining `app.outbox_events` outside DB locks."""

    def __init__(
        self,
        settings: Settings,
        *,
        n8n_client: N8nWebhookClient | None = None,
        max_attempts: int = 5,
        lease_seconds: int = 120,
        worker_id: str | None = None,
    ) -> None:
        self._settings = settings
        self._n8n = n8n_client or N8nWebhookClient(settings)
        self._max_attempts = max(1, int(max_attempts))
        self._lease_seconds = max(10, int(lease_seconds))
        host = socket.gethostname()[:24] or "worker"
        self._worker_id = worker_id or f"outbox:{host}:{os.getpid()}:{uuid.uuid4().hex[:8]}"

    def publish_batch(self, *, batch_size: int = 25, now: datetime | None = None) -> int:
        mode = self._settings.communication_orchestrator_mode
        if mode == "python":
            return 0
        if mode == "shadow" and not self._n8n.is_configured:
            return 0

        ref_now = now or datetime.now(UTC)
        lease_until_iso = (ref_now + timedelta(seconds=self._lease_seconds)).isoformat()
        claimed: list[ClaimedOutboxEvent] = []
        try:
            with open_backend_service_transaction(self._settings) as conn:
                rows = conn.execute(
                    """
                    SELECT id, aggregate_type, aggregate_id, event_type,
                           correlation_id, idempotency_key, safe_payload
                    FROM app.outbox_events
                    WHERE delivery_status = 'PENDING'
                      AND aggregate_type <> 'webhook_hmac_verification'
                      AND (
                          safe_payload->>'_next_retry_at' IS NULL
                          OR (safe_payload->>'_next_retry_at')::timestamptz <= %s
                      )
                      AND (
                          safe_payload->>'_lease_until' IS NULL
                          OR (safe_payload->>'_lease_until')::timestamptz <= %s
                      )
                    ORDER BY created_at ASC
                    LIMIT %s
                    FOR UPDATE SKIP LOCKED
                    """,
                    (ref_now, ref_now, max(1, min(100, int(batch_size)))),
                ).fetchall()
                for row in rows:
                    payload = dict(row[6]) if isinstance(row[6], dict) else {}
                    attempts = int(payload.get("_publish_attempts") or 0) + 1
                    payload["_publish_attempts"] = attempts
                    payload["_lease_owner"] = self._worker_id
                    payload["_lease_until"] = lease_until_iso
                    conn.execute(
                        "UPDATE app.outbox_events SET safe_payload = %s::jsonb WHERE id = %s",
                        (json.dumps(payload), row[0]),
                    )
                    claimed.append(
                        ClaimedOutboxEvent(
                            id=row[0],
                            aggregate_type=str(row[1]),
                            aggregate_id=row[2],
                            event_type=str(row[3]),
                            correlation_id=row[4],
                            idempotency_key=str(row[5]),
                            safe_payload=payload,
                            attempt_count=attempts,
                            lease_owner=self._worker_id,
                        )
                    )
        except (errors.UndefinedTable, errors.InsufficientPrivilege) as exc:
            logger.debug("Skipping outbox publish sweep (%s)", type(exc).__name__)
            return 0

        if not claimed:
            return 0

        outcomes: list[tuple[uuid.UUID, str, dict[str, Any], str]] = []
        published = 0
        for ev in claimed:
            trigger = {
                "event_id": ev.idempotency_key,
                "event_type": ev.event_type,
                "correlation_id": str(ev.correlation_id),
                "aggregate_type": ev.aggregate_type,
                "aggregate_id": str(ev.aggregate_id),
                "orchestrator_mode": mode,
                "entity_refs": {
                    k: v
                    for k, v in ev.safe_payload.items()
                    if not str(k).startswith("_") and str(k).lower() not in _FORBIDDEN_PAYLOAD_KEYS
                },
            }
            next_payload = dict(ev.safe_payload)
            next_payload.pop("_lease_owner", None)
            next_payload.pop("_lease_until", None)
            try:
                self._n8n.dispatch_trigger(trigger)
                next_payload.pop("_last_error", None)
                next_payload.pop("_next_retry_at", None)
                outcomes.append((ev.id, "PUBLISHED", next_payload, ev.lease_owner))
                published += 1
            except N8nDispatchError as exc:
                next_payload["_last_error"] = f"{exc.code}: {redact_secrets(exc.detail)[:160]}"
                terminal = (not exc.retryable) or (ev.attempt_count >= self._max_attempts)
                if terminal:
                    next_payload.pop("_next_retry_at", None)
                    outcomes.append((ev.id, "FAILED", next_payload, ev.lease_owner))
                else:
                    backoff_s = _compute_backoff_seconds(ev.attempt_count)
                    next_payload["_next_retry_at"] = (
                        ref_now + timedelta(seconds=backoff_s)
                    ).isoformat()
                    outcomes.append((ev.id, "PENDING", next_payload, ev.lease_owner))

        with open_backend_service_transaction(self._settings) as conn:
            for ev_id, status_val, updated_payload, lease_owner in outcomes:
                conn.execute(
                    """
                    UPDATE app.outbox_events
                    SET delivery_status = %s,
                        safe_payload = %s::jsonb,
                        published_at = CASE
                            WHEN %s = 'PUBLISHED' THEN COALESCE(published_at, now())
                            ELSE published_at
                        END
                    WHERE id = %s
                      AND safe_payload->>'_lease_owner' = %s
                    """,
                    (status_val, json.dumps(updated_payload), status_val, ev_id, lease_owner),
                )
        return published
