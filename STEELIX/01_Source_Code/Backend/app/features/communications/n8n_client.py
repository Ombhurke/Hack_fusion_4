"""n8n outbound webhook client and repository port for communication state."""

from __future__ import annotations

import json
import threading
import time
import uuid
from dataclasses import dataclass, field
from datetime import UTC, datetime
from typing import Any, Protocol

import httpx

from app.core.config import Settings
from app.features.ai_case.guardrails import redact_secrets
from app.features.communications.schemas import (
    CommunicationChannel,
    CommunicationEventPayload,
    DeliveryTrackingStatus,
    WorkerAckState,
)
from app.features.communications.security import sign_n8n_webhook_payload


class N8nDispatchError(RuntimeError):
    """Raised when dispatching an event to n8n fails (retryable or configuration error)."""

    def __init__(self, code: str, detail: str, *, retryable: bool = True) -> None:
        super().__init__(detail)
        self.code = code
        self.detail = detail
        self.retryable = retryable


class N8nWebhookClient:
    """Sends signed structured JSON events from FastAPI to n8n Central Router webhook."""

    def __init__(self, settings: Settings) -> None:
        self._settings = settings

    @property
    def is_configured(self) -> bool:
        return bool((self._settings.n8n_webhook_url or "").strip())

    def dispatch_event(self, payload: CommunicationEventPayload) -> dict[str, Any]:
        return self._post_signed(
            body_obj=payload.model_dump(mode="json"),
            event_id=payload.event_id,
            correlation_id=payload.correlation_id,
            event_type=payload.event_type,
            require_signature=(self._settings.app_env.lower() == "production"),
        )

    def dispatch_trigger(self, trigger: dict[str, Any]) -> dict[str, Any]:
        """Send a minimal, PII-free, HMAC-signed trigger so n8n pulls recipients from backend."""
        return self._post_signed(
            body_obj=trigger,
            event_id=str(trigger.get("event_id") or ""),
            correlation_id=str(trigger.get("correlation_id") or ""),
            event_type=str(trigger.get("event_type") or "domain.event"),
            require_signature=True,
        )

    def _post_signed(
        self,
        *,
        body_obj: dict[str, Any],
        event_id: str,
        correlation_id: str,
        event_type: str,
        require_signature: bool = True,
    ) -> dict[str, Any]:
        url = (self._settings.n8n_webhook_url or "").strip()
        if not url:
            raise N8nDispatchError(
                "N8N_WEBHOOK_UNCONFIGURED",
                "N8N_WEBHOOK_URL is not configured.",
                retryable=False,
            )
        if self._settings.app_env.lower() == "production" and not url.lower().startswith(
            "https://"
        ):
            raise N8nDispatchError(
                "N8N_WEBHOOK_INSECURE_URL",
                "N8N_WEBHOOK_URL must use HTTPS in production.",
                retryable=False,
            )
        secret = (self._settings.n8n_webhook_secret or "").strip()
        if require_signature and len(secret) < 16:
            raise N8nDispatchError(
                "N8N_WEBHOOK_SECRET_UNCONFIGURED",
                "N8N_WEBHOOK_SECRET (>=16 chars) is required for HMAC-signed webhook dispatch.",
                retryable=False,
            )
        body_bytes = json.dumps(body_obj, separators=(",", ":")).encode("utf-8")
        headers: dict[str, str] = {
            "Content-Type": "application/json",
            "X-Event-Id": event_id,
            "X-Correlation-Id": correlation_id,
            "X-Event-Type": event_type,
        }
        if secret:
            headers["X-LokSuno-Signature"] = sign_n8n_webhook_payload(
                secret=secret,
                raw_body=body_bytes,
                timestamp=str(int(time.time())),
            )
        # Defense-in-depth layer 1 static header for n8n Webhook headerAuth (never replaces HMAC).
        header_secret = (
            getattr(self._settings, "n8n_dispatcher_header_secret", None) or ""
        ).strip()
        if header_secret:
            headers["X-HackFusion-Webhook-Secret"] = header_secret
        timeout = max(1.0, float(self._settings.n8n_request_timeout_seconds or 10.0))
        try:
            resp = httpx.post(url, content=body_bytes, headers=headers, timeout=timeout)
        except httpx.TimeoutException as exc:
            raise N8nDispatchError(
                "N8N_WEBHOOK_TIMEOUT",
                f"n8n webhook timed out after {timeout:.1f}s.",
                retryable=True,
            ) from exc
        except httpx.HTTPError as exc:
            raise N8nDispatchError(
                "N8N_WEBHOOK_UNAVAILABLE",
                f"n8n webhook request failed: {redact_secrets(str(exc))[:180]}",
                retryable=True,
            ) from exc

        if resp.status_code >= 500 or resp.status_code == 429:
            raise N8nDispatchError(
                "N8N_WEBHOOK_TEMP_FAILURE",
                f"n8n webhook returned HTTP {resp.status_code}.",
                retryable=True,
            )
        if resp.status_code >= 400:
            raise N8nDispatchError(
                "N8N_WEBHOOK_REJECTED",
                f"n8n webhook rejected event with HTTP {resp.status_code}.",
                retryable=False,
            )
        try:
            data = resp.json()
            return data if isinstance(data, dict) else {"status": "accepted"}
        except ValueError:
            return {"status": "accepted", "http_status": resp.status_code}


@dataclass
class StoredWorkerAckState:
    """In-memory or DB-hydrated authoritative worker acknowledgement record."""

    assignment_id: str
    work_order_id: str | None = None
    grievance_id: str | None = None
    worker_id: str | None = None
    worker_name: str | None = None
    worker_email: str | None = None
    worker_phone_e164: str | None = None
    whatsapp_opt_in: bool = False
    acknowledgement_status: WorkerAckState = "PENDING"
    delivery_status: DeliveryTrackingStatus = "QUEUED"
    last_channel: CommunicationChannel | None = None
    provider_message_id: str | None = None
    twilio_call_sid: str | None = None
    elevenlabs_conversation_id: str | None = None
    clarification_note: str | None = None
    decision_source: str | None = None
    reassignment_required: bool = False
    officer_alert_required: bool = False
    escalation_reason: str | None = None
    decided_at: datetime | None = None
    version: int = 1
    updated_at: datetime = field(default_factory=lambda: datetime.now(UTC))


@dataclass
class StoredDeliveryLog:
    """Immutable per-channel delivery / acknowledgement audit record."""

    id: uuid.UUID
    idempotency_key: str
    event_id: str | None
    assignment_id: str | None
    work_order_id: str | None
    grievance_id: str | None
    recipient_id: str | None
    communication_channel: CommunicationChannel
    delivery_status: DeliveryTrackingStatus | None
    acknowledgement_status: WorkerAckState | None
    provider_message_id: str | None
    call_sid: str | None
    conversation_id: str | None
    error_code: str | None
    error_summary: str | None
    correlation_id: str | None
    created_at: datetime


class EventPayloadConflictError(RuntimeError):
    """Raised when an existing event_id is replayed with a different raw payload hash."""


class CommunicationRepository(Protocol):
    def get_event(self, event_id: str) -> dict[str, Any] | None: ...

    def save_event(self, event_id: str, record: dict[str, Any]) -> None: ...

    def record_verified_webhook(
        self,
        *,
        event_id: str,
        body_sha256: str,
        verified_timestamp: int,
        correlation_id: str | None = None,
    ) -> bool:
        """Atomically persist verified webhook hash; return True if duplicate replay.

        Raises ``EventPayloadConflictError`` if ``event_id`` exists with a different hash.
        """
        ...

    def get_worker_state(self, assignment_id: str) -> StoredWorkerAckState | None: ...

    def save_worker_state(self, state: StoredWorkerAckState) -> None: ...

    def has_delivery_log(self, idempotency_key: str) -> bool: ...

    def append_delivery_log(self, entry: StoredDeliveryLog) -> None: ...

    def list_delivery_logs(self, assignment_id: str | None = None) -> list[StoredDeliveryLog]: ...

    def find_latest_assignment_for_phone(self, phone_e164: str) -> StoredWorkerAckState | None: ...


class InMemoryCommunicationRepository:
    """Thread-safe in-memory repository for isolated tests & fallback execution."""

    def __init__(self) -> None:
        self._lock = threading.RLock()
        self._events: dict[str, dict[str, Any]] = {}
        self._verified_webhooks: dict[str, str] = {}
        self._states: dict[str, StoredWorkerAckState] = {}
        self._logs: list[StoredDeliveryLog] = []
        self._log_keys: set[str] = set()

    def record_verified_webhook(
        self,
        *,
        event_id: str,
        body_sha256: str,
        verified_timestamp: int,
        correlation_id: str | None = None,
    ) -> bool:
        with self._lock:
            existing = self._verified_webhooks.get(event_id)
            if existing is not None:
                if existing != body_sha256:
                    raise EventPayloadConflictError(
                        "event_id was already verified with a different payload hash."
                    )
                return True
            self._verified_webhooks[event_id] = body_sha256
            return False

    def get_event(self, event_id: str) -> dict[str, Any] | None:
        with self._lock:
            val = self._events.get(event_id)
            return dict(val) if val is not None else None

    def save_event(self, event_id: str, record: dict[str, Any]) -> None:
        with self._lock:
            self._events[event_id] = dict(record)

    def get_worker_state(self, assignment_id: str) -> StoredWorkerAckState | None:
        with self._lock:
            st = self._states.get(assignment_id)
            if st is None:
                return None
            return StoredWorkerAckState(**st.__dict__)

    def save_worker_state(self, state: StoredWorkerAckState) -> None:
        with self._lock:
            self._states[state.assignment_id] = StoredWorkerAckState(**state.__dict__)

    def has_delivery_log(self, idempotency_key: str) -> bool:
        with self._lock:
            return idempotency_key in self._log_keys

    def append_delivery_log(self, entry: StoredDeliveryLog) -> None:
        with self._lock:
            if entry.idempotency_key in self._log_keys:
                return
            self._log_keys.add(entry.idempotency_key)
            self._logs.append(entry)

    def list_delivery_logs(self, assignment_id: str | None = None) -> list[StoredDeliveryLog]:
        with self._lock:
            if assignment_id is None:
                return list(self._logs)
            return [x for x in self._logs if x.assignment_id == assignment_id]

    def find_latest_assignment_for_phone(self, phone_e164: str) -> StoredWorkerAckState | None:
        with self._lock:
            matches = [
                st
                for st in self._states.values()
                if st.worker_phone_e164 == phone_e164
                and st.acknowledgement_status not in {"ACCEPTED", "DECLINED"}
            ]
            if not matches:
                return None
            matches.sort(key=lambda s: s.updated_at, reverse=True)
            return StoredWorkerAckState(**matches[0].__dict__)
