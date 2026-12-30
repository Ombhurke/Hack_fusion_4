"""PostgreSQL CommunicationRepository mapped to the actual LIVE Supabase schema.

Zero duplicate tables: writes strictly to live `app.outbox_events`,
`app.contractor_assignments`, and `app.contractor_communication_logs`.
Masks all recipient emails/phones before persisting audit logs.
"""

from __future__ import annotations

import json
import uuid
from datetime import UTC, datetime
from typing import Any

from psycopg import errors

from app.core.config import Settings
from app.core.database import open_backend_service_transaction
from app.features.communications.n8n_client import (
    EventPayloadConflictError,
    StoredDeliveryLog,
    StoredWorkerAckState,
)
from app.features.communications.recipient_resolver import mask_contact_value
from app.features.communications.schemas import (
    CommunicationChannel,
    DeliveryTrackingStatus,
    WorkerAckState,
)

# Map internal orchestration channels/statuses -> live app.contractor_communication_logs CHECKs
_CHANNEL_TO_LIVE: dict[CommunicationChannel, str] = {
    "email": "EMAIL",
    "whatsapp": "WHATSAPP",
    "voice_call": "PHONE_CALL",
    "in_app": "IN_APP",
}

_LIVE_TO_CHANNEL: dict[str, CommunicationChannel] = {
    "EMAIL": "email",
    "WHATSAPP": "whatsapp",
    "PHONE_CALL": "voice_call",
    "IN_APP": "in_app",
}

_DELIVERY_TO_LIVE: dict[DeliveryTrackingStatus, str] = {
    "QUEUED": "QUEUED",
    "SENT": "SENT",
    "DELIVERED": "DELIVERED",
    "READ": "DELIVERED",
    "FAILED": "FAILED",
}

_LIVE_TO_DELIVERY: dict[str, DeliveryTrackingStatus] = {
    "QUEUED": "QUEUED",
    "SENT": "SENT",
    "DELIVERED": "DELIVERED",
    "FAILED": "FAILED",
    "RECEIVED": "DELIVERED",
    "PROVIDER_NOT_CONFIGURED": "FAILED",
    "SKIPPED_SANDBOX_POLICY": "FAILED",
}

# Map internal orchestration states -> live app.contractor_assignments.assignment_status enum
_ACK_TO_LIVE_ASSIGNMENT_STATUS: dict[WorkerAckState, str] = {
    "PENDING": "PENDING_CONFIRMATION",
    "EMAIL_SENT": "PENDING_CONFIRMATION",
    "WHATSAPP_SENT": "PENDING_CONFIRMATION",
    "CALL_INITIATED": "PENDING_CONFIRMATION",
    "ACCEPTED": "ACCEPTED",
    "DECLINED": "REJECTED",
    "CLARIFICATION_REQUESTED": "PENDING_CONFIRMATION",
    "NO_RESPONSE": "EXPIRED",
    "FAILED": "PENDING_CONFIRMATION",
    "ESCALATED": "PENDING_CONFIRMATION",
}

_LIVE_ASSIGNMENT_TO_ACK: dict[str, WorkerAckState] = {
    "PENDING_CONFIRMATION": "PENDING",
    "ACCEPTED": "ACCEPTED",
    "REJECTED": "DECLINED",
    "EXPIRED": "NO_RESPONSE",
    "IN_PROGRESS": "ACCEPTED",
    "COMPLETED": "ACCEPTED",
    "REASSIGNED": "DECLINED",
    "CANCELLED": "DECLINED",
}


def _safe_uuid(value: str | None) -> uuid.UUID | None:
    if not value:
        return None
    try:
        return uuid.UUID(str(value))
    except ValueError:
        return None


class PostgresCommunicationRepository:
    """Durable repository targeting live Supabase `app.outbox_events` & contractor tables."""

    def __init__(self, settings: Settings) -> None:
        self._settings = settings

    def get_event(self, event_id: str) -> dict[str, Any] | None:
        with open_backend_service_transaction(self._settings) as conn:
            row = conn.execute(
                """
                SELECT idempotency_key, correlation_id, event_type, aggregate_id,
                       delivery_status, safe_payload, created_at
                FROM app.outbox_events
                WHERE idempotency_key = %s
                LIMIT 1
                """,
                (event_id,),
            ).fetchone()
            if row is None:
                return None
            return {
                "event_id": str(row[0]),
                "correlation_id": str(row[1]),
                "event_type": str(row[2]),
                "grievance_id": str(row[3]),
                "dispatch_status": "DISPATCHED" if row[4] == "PUBLISHED" else str(row[4]),
                "safe_payload": row[5] if isinstance(row[5], dict) else {},
                "created_at": row[6].isoformat() if isinstance(row[6], datetime) else None,
            }

    def save_event(self, event_id: str, record: dict[str, Any]) -> None:
        agg_id = _safe_uuid(record.get("grievance_id")) or uuid.uuid5(
            uuid.NAMESPACE_URL, f"loksuno-agg:{record.get('grievance_id') or event_id}"
        )
        corr_id = _safe_uuid(record.get("correlation_id")) or uuid.uuid5(
            uuid.NAMESPACE_URL, f"loksuno-corr:{record.get('correlation_id') or event_id}"
        )
        raw_status = str(record.get("dispatch_status") or "PENDING")
        delivery_status = (
            "PUBLISHED"
            if raw_status in {"DISPATCHED", "SHADOW_LOGGED", "LOCAL_PYTHON"}
            else ("FAILED" if raw_status == "FAILED" else "PENDING")
        )
        safe_payload = {
            "assignment_id": record.get("assignment_id"),
            "work_order_id": record.get("work_order_id"),
            "recipient_type": record.get("recipient_type"),
            "dispatch_status": raw_status,
            "detail": record.get("detail"),
        }
        with open_backend_service_transaction(self._settings) as conn:
            conn.execute(
                """
                INSERT INTO app.outbox_events (
                    aggregate_type, aggregate_id, event_type, schema_version,
                    correlation_id, actor_kind, actor_id, safe_payload,
                    idempotency_key, delivery_status, published_at
                )
                VALUES (
                    'communication_event', %s, %s, 1,
                    %s, 'system', 'communications-service', %s::jsonb,
                    %s, %s, CASE WHEN %s = 'PUBLISHED' THEN now() ELSE NULL END
                )
                ON CONFLICT (idempotency_key) DO UPDATE
                SET delivery_status = EXCLUDED.delivery_status,
                    safe_payload = EXCLUDED.safe_payload,
                    published_at = COALESCE(app.outbox_events.published_at, EXCLUDED.published_at)
                """,
                (
                    agg_id,
                    str(record.get("event_type") or "communication.event"),
                    corr_id,
                    json.dumps(safe_payload),
                    event_id,
                    delivery_status,
                    delivery_status,
                ),
            )

    def record_verified_webhook(
        self,
        *,
        event_id: str,
        body_sha256: str,
        verified_timestamp: int,
        correlation_id: str | None = None,
    ) -> bool:
        """Persist verified HMAC event hash atomically in dedicated `app.webhook_hmac_replays`.

        Returns True on idempotent duplicate (same event_id + same body_sha256).
        Raises EventPayloadConflictError on event_id reuse with a different payload hash.
        """
        clean_id = event_id.strip()[:160]
        corr_uuid = _safe_uuid(correlation_id)
        with open_backend_service_transaction(self._settings) as conn:
            inserted = conn.execute(
                """
                INSERT INTO app.webhook_hmac_replays (
                    event_id, body_sha256, verified_timestamp, correlation_id
                )
                VALUES (%s, %s, %s, %s)
                ON CONFLICT (event_id) DO NOTHING
                RETURNING event_id
                """,
                (clean_id, body_sha256, int(verified_timestamp), corr_uuid),
            ).fetchone()
            if inserted is not None:
                return False
            existing = conn.execute(
                """
                SELECT body_sha256
                FROM app.webhook_hmac_replays
                WHERE event_id = %s
                LIMIT 1
                """,
                (clean_id,),
            ).fetchone()
            stored_hash = str(existing[0]) if existing and existing[0] else ""
            if stored_hash != body_sha256:
                raise EventPayloadConflictError(
                    "event_id was already verified with a different payload hash."
                )
            return True

    def get_worker_state(self, assignment_id: str) -> StoredWorkerAckState | None:
        aid = _safe_uuid(assignment_id)
        if aid is None:
            return None
        with open_backend_service_transaction(self._settings) as conn:
            try:
                with conn.cursor() as cur:
                    cur.execute("SAVEPOINT comm_get_ext_cols")
                    row = cur.execute(
                        """
                        SELECT ca.id, ca.grievance_id, ca.contractor_contact_id,
                               ca.assignment_status, ca.confirmation_decision_note,
                               ca.confirmed_at, ca.phone_fallback_last_status, ca.updated_at,
                               fc.full_name, fc.email, fc.whatsapp_phone, fc.whatsapp_opt_in_status,
                               ca.elevenlabs_conversation_id, ca.twilio_call_sid,
                               ca.escalation_reason, ca.clarification_note,
                               ca.ack_decision_source, wo.id
                        FROM app.contractor_assignments ca
                        JOIN app.field_contacts fc ON fc.id = ca.contractor_contact_id
                        LEFT JOIN app.work_orders wo ON wo.contractor_assignment_id = ca.id
                        WHERE ca.id = %s
                        LIMIT 1
                        """,
                        (aid,),
                    ).fetchone()
                    cur.execute("RELEASE SAVEPOINT comm_get_ext_cols")
                    has_ext = True
            except errors.UndefinedColumn:
                with conn.cursor() as cur:
                    cur.execute("ROLLBACK TO SAVEPOINT comm_get_ext_cols")
                    row = cur.execute(
                        """
                        SELECT ca.id, ca.grievance_id, ca.contractor_contact_id,
                               ca.assignment_status, ca.confirmation_decision_note,
                               ca.confirmed_at, ca.phone_fallback_last_status, ca.updated_at,
                               fc.full_name, fc.email, fc.whatsapp_phone, fc.whatsapp_opt_in_status
                        FROM app.contractor_assignments ca
                        JOIN app.field_contacts fc ON fc.id = ca.contractor_contact_id
                        WHERE ca.id = %s
                        LIMIT 1
                        """,
                        (aid,),
                    ).fetchone()
                    has_ext = False
            if row is None:
                return None
            live_status = str(row[3])
            ack_status = _LIVE_ASSIGNMENT_TO_ACK.get(live_status, "PENDING")
            raw_progress = str(row[6]) if row[6] else None
            if live_status == "PENDING_CONFIRMATION" and raw_progress in {
                "EMAIL_SENT",
                "WHATSAPP_SENT",
                "CALL_INITIATED",
                "CLARIFICATION_REQUESTED",
                "FAILED",
                "ESCALATED",
            }:
                ack_status = raw_progress  # type: ignore[assignment]
            note_val = (str(row[15]) if has_ext and row[15] else None) or (
                str(row[4]) if row[4] else None
            )
            return StoredWorkerAckState(
                assignment_id=str(row[0]),
                work_order_id=str(row[17]) if has_ext and row[17] else None,
                grievance_id=str(row[1]),
                worker_id=str(row[2]),
                acknowledgement_status=ack_status,
                delivery_status="SENT" if raw_progress else "QUEUED",
                clarification_note=note_val,
                decided_at=row[5],
                reassignment_required=(live_status in {"REJECTED", "REASSIGNED"}),
                officer_alert_required=(
                    live_status in {"REJECTED", "EXPIRED"}
                    or ack_status in {"CLARIFICATION_REQUESTED", "FAILED", "ESCALATED"}
                ),
                worker_name=str(row[8]) if row[8] else None,
                worker_email=str(row[9]) if row[9] else None,
                worker_phone_e164=str(row[10]) if row[10] else None,
                whatsapp_opt_in=(str(row[11]) == "opted_in"),
                elevenlabs_conversation_id=str(row[12]) if has_ext and row[12] else None,
                twilio_call_sid=str(row[13]) if has_ext and row[13] else None,
                escalation_reason=str(row[14]) if has_ext and row[14] else None,
                decision_source=str(row[16]) if has_ext and row[16] else None,
                updated_at=row[7] or datetime.now(UTC),
            )

    def save_worker_state(self, state: StoredWorkerAckState) -> None:
        aid = _safe_uuid(state.assignment_id)
        if aid is None:
            return
        target_status = _ACK_TO_LIVE_ASSIGNMENT_STATUS.get(
            state.acknowledgement_status, "PENDING_CONFIRMATION"
        )
        with open_backend_service_transaction(self._settings) as conn:
            try:
                with conn.cursor() as cur:
                    cur.execute("SAVEPOINT comm_ext_cols")
                    cur.execute(
                        """
                        UPDATE app.contractor_assignments
                        SET assignment_status = %s,
                            confirmation_decision_note = COALESCE(%s, confirmation_decision_note),
                            confirmed_at = CASE
                                WHEN %s = 'ACCEPTED' THEN COALESCE(confirmed_at, now())
                                ELSE confirmed_at
                            END,
                            phone_fallback_last_status = COALESCE(%s, phone_fallback_last_status),
                            elevenlabs_conversation_id = COALESCE(%s, elevenlabs_conversation_id),
                            twilio_call_sid = COALESCE(%s, twilio_call_sid),
                            escalation_reason = COALESCE(%s, escalation_reason),
                            clarification_note = COALESCE(%s, clarification_note),
                            ack_decision_source = COALESCE(%s, ack_decision_source),
                            updated_at = now()
                        WHERE id = %s
                        """,
                        (
                            target_status,
                            state.clarification_note,
                            target_status,
                            state.acknowledgement_status,
                            state.elevenlabs_conversation_id,
                            state.twilio_call_sid,
                            state.escalation_reason,
                            state.clarification_note,
                            state.decision_source,
                            aid,
                        ),
                    )
                    cur.execute("RELEASE SAVEPOINT comm_ext_cols")
            except errors.UndefinedColumn:
                with conn.cursor() as cur:
                    cur.execute("ROLLBACK TO SAVEPOINT comm_ext_cols")
                    cur.execute(
                        """
                        UPDATE app.contractor_assignments
                        SET assignment_status = %s,
                            confirmation_decision_note = COALESCE(%s, confirmation_decision_note),
                            confirmed_at = CASE
                                WHEN %s = 'ACCEPTED' THEN COALESCE(confirmed_at, now())
                                ELSE confirmed_at
                            END,
                            phone_fallback_last_status = COALESCE(%s, phone_fallback_last_status),
                            updated_at = now()
                        WHERE id = %s
                        """,
                        (
                            target_status,
                            state.clarification_note,
                            target_status,
                            state.acknowledgement_status,
                            aid,
                        ),
                    )

    def has_delivery_log(self, idempotency_key: str) -> bool:
        with open_backend_service_transaction(self._settings) as conn:
            row = conn.execute(
                """
                SELECT 1
                FROM app.contractor_communication_logs
                WHERE idempotency_key = %s
                LIMIT 1
                """,
                (idempotency_key,),
            ).fetchone()
            return row is not None

    def append_delivery_log(self, entry: StoredDeliveryLog) -> None:
        gid = _safe_uuid(entry.grievance_id)
        if gid is None:
            return
        aid = _safe_uuid(entry.assignment_id)
        live_channel = _CHANNEL_TO_LIVE.get(entry.communication_channel, "IN_APP")
        live_delivery = _DELIVERY_TO_LIVE.get(entry.delivery_status or "SENT", "SENT")
        event_stage = str(
            "READ"
            if entry.delivery_status == "READ" and not entry.acknowledgement_status
            else (entry.acknowledgement_status or "DELIVERY_UPDATE")
        )
        provider_name = (
            "elevenlabs"
            if entry.conversation_id
            else (
                "twilio" if entry.call_sid or entry.communication_channel == "whatsapp" else "n8n"
            )
        )
        with open_backend_service_transaction(self._settings) as conn:
            conn.execute(
                """
                INSERT INTO app.contractor_communication_logs (
                    assignment_id, grievance_id, audience, channel, event_stage,
                    recipient_masked, body_preview, delivery_status,
                    provider_name, provider_message_sid, error_code, error_detail,
                    idempotency_key
                )
                VALUES (%s, %s, 'CONTRACTOR', %s, %s, %s, %s, %s, %s, %s, %s, %s, %s)
                ON CONFLICT (idempotency_key) DO NOTHING
                """,
                (
                    aid,
                    gid,
                    live_channel,
                    event_stage,
                    mask_contact_value(entry.recipient_id),
                    (entry.error_summary or "communication event recorded")[:200],
                    live_delivery,
                    provider_name,
                    entry.provider_message_id or entry.call_sid or entry.conversation_id,
                    entry.error_code,
                    entry.error_summary,
                    entry.idempotency_key,
                ),
            )

    def list_delivery_logs(self, assignment_id: str | None = None) -> list[StoredDeliveryLog]:
        aid = _safe_uuid(assignment_id)
        with open_backend_service_transaction(self._settings) as conn:
            if aid is not None:
                rows = conn.execute(
                    """
                    SELECT id, idempotency_key, assignment_id, grievance_id,
                           channel, delivery_status, event_stage, provider_name,
                           provider_message_sid, error_code, error_detail, attempted_at
                    FROM app.contractor_communication_logs
                    WHERE assignment_id = %s
                    ORDER BY attempted_at ASC
                    """,
                    (aid,),
                ).fetchall()
            else:
                rows = conn.execute(
                    """
                    SELECT id, idempotency_key, assignment_id, grievance_id,
                           channel, delivery_status, event_stage, provider_name,
                           provider_message_sid, error_code, error_detail, attempted_at
                    FROM app.contractor_communication_logs
                    ORDER BY attempted_at DESC
                    LIMIT 200
                    """
                ).fetchall()
            out: list[StoredDeliveryLog] = []
            for r in rows:
                channel = _LIVE_TO_CHANNEL.get(str(r[4]).upper(), "in_app")
                deliv = _LIVE_TO_DELIVERY.get(str(r[5]).upper(), "SENT")
                prov = str(r[7] or "").lower()
                sid = str(r[8]) if r[8] else None
                out.append(
                    StoredDeliveryLog(
                        id=r[0],
                        idempotency_key=str(r[1]),
                        event_id=None,
                        assignment_id=str(r[2]) if r[2] else None,
                        work_order_id=None,
                        grievance_id=str(r[3]),
                        recipient_id=None,
                        communication_channel=channel,
                        delivery_status=deliv,
                        acknowledgement_status=None,
                        provider_message_id=sid if prov not in {"elevenlabs"} else None,
                        call_sid=sid if prov == "twilio" and channel == "voice_call" else None,
                        conversation_id=sid if prov == "elevenlabs" else None,
                        error_code=str(r[9]) if r[9] else None,
                        error_summary=str(r[10]) if r[10] else None,
                        correlation_id=None,
                        created_at=r[11] or datetime.now(UTC),
                    )
                )
            return out

    def find_latest_assignment_for_phone(self, phone_e164: str) -> StoredWorkerAckState | None:
        digits = "".join(ch for ch in phone_e164 if ch.isdigit())
        candidates = [phone_e164]
        if digits:
            candidates.append(digits)
            if digits.startswith("91") and len(digits) == 12:
                candidates.append(digits[2:])
        with open_backend_service_transaction(self._settings) as conn:
            row = conn.execute(
                """
                SELECT ca.id
                FROM app.contractor_assignments ca
                JOIN app.field_contacts fc ON fc.id = ca.contractor_contact_id
                WHERE (
                    fc.whatsapp_phone = ANY(%s)
                    OR regexp_replace(COALESCE(fc.whatsapp_phone, ''), '[^0-9]', '', 'g') = ANY(%s)
                )
                  AND ca.assignment_status = 'PENDING_CONFIRMATION'
                ORDER BY ca.updated_at DESC
                LIMIT 1
                """,
                (candidates, candidates),
            ).fetchone()
            if row is None:
                return None
            return self.get_worker_state(str(row[0]))
