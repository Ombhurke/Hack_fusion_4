"""Phase 2 tests: outbox leases, HMAC signing, prod config & single delivery owner."""

from __future__ import annotations

import hashlib
import hmac
import json
import os
import uuid
from collections.abc import Iterator
from contextlib import contextmanager
from datetime import UTC, datetime, timedelta
from pathlib import Path
from typing import Any
from urllib.parse import urlparse

import httpx
import psycopg
import pytest
from psycopg import errors

from app.core.config import Settings, validate_production_communications_config
from app.features.communications import outbox_publisher as op_mod
from app.features.communications.n8n_client import N8nDispatchError, N8nWebhookClient
from app.features.communications.outbox_publisher import (
    OutboxEventPublisher,
    _compute_backoff_seconds,
    _sanitize_trigger_payload,
    emit_domain_event_in_tx,
)
from app.features.communications.service import CommunicationOrchestrationService
from app.features.notifications import service as notif_service
from app.features.notifications.service import NotificationTransportError, SmtpNotificationTransport
from app.main import create_app

REPO_ROOT = Path(__file__).resolve().parents[2]


def _settings(**overrides: Any) -> Settings:
    base: dict[str, Any] = {
        "app_env": "test",
        "communication_orchestrator_mode": "n8n",
        "n8n_base_url": "https://grievance.app.n8n.cloud",
        "n8n_webhook_url": "https://example.n8n.test/webhook/loksuno-events",
        "n8n_webhook_secret": "test-webhook-secret-123456",
        "communications_internal_token": "test-internal-token-123456",
        "communications_action_token_secret": "test-action-secret-1234567890",
        "public_api_base_url": "https://api.loksuno.gov.in",
        "public_app_base_url": "https://app.loksuno.gov.in",
        "geocoding_contact_email": "ops@loksuno.gov.in",
        "email_delivery_mode": "disabled",
    }
    base.update(overrides)
    return Settings(**base)


class _FakeConn:
    def __init__(self, rows: list[tuple[Any, ...]] | None = None) -> None:
        self.rows = rows or []
        self.claim_updates: list[tuple[Any, ...]] = []
        self.final_updates: list[tuple[Any, ...]] = []
        self.inserts: list[tuple[str, tuple[Any, ...]]] = []

    def execute(self, sql: str, params: tuple[Any, ...] = ()) -> _FakeConn:
        norm = " ".join(sql.split())
        if norm.startswith("INSERT INTO app.outbox_events"):
            self.inserts.append((norm, params))
        elif "SET safe_payload = %s::jsonb WHERE id = %s" in norm:
            self.claim_updates.append(params)
        elif "SET delivery_status = %s" in norm:
            self.final_updates.append(params)
        return self

    def fetchall(self) -> list[tuple[Any, ...]]:
        return list(self.rows)

    def fetchone(self) -> tuple[Any, ...] | None:
        return (uuid.uuid4(),) if self.inserts else None


def test_outbox_payload_rejects_pii_and_emits_idempotent_trigger() -> None:
    for forbidden in ("email", "phone_e164", "raw_complaint_text", "secret", "api_key"):
        with pytest.raises(ValueError, match=forbidden):
            _sanitize_trigger_payload({forbidden: "sensitive-value"})

    conn = _FakeConn()
    ev_id = emit_domain_event_in_tx(
        conn,  # type: ignore[arg-type]
        aggregate_type="grievance",
        aggregate_id=uuid.uuid4(),
        event_type="grievance.assigned",
        correlation_id=uuid.uuid4(),
        idempotency_key="grv-assign:1",
        safe_payload={"grievance_id": "G1", "department_id": "D1"},
    )
    assert ev_id is not None
    assert "ON CONFLICT (idempotency_key) DO NOTHING" in conn.inserts[0][0]


def test_no_competing_python_resend_sender() -> None:
    # Resend belongs strictly to Phase 3 n8n Email Delivery workflow (single owner per channel)
    assert not hasattr(notif_service, "ResendNotificationTransport")


def test_outbox_publisher_python_mode_noop() -> None:
    assert (
        OutboxEventPublisher(_settings(communication_orchestrator_mode="python")).publish_batch()
        == 0
    )


def test_outbox_publisher_lease_fencing_backoff_and_retry(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    ev1, ev2, ev3 = uuid.uuid4(), uuid.uuid4(), uuid.uuid4()
    corr, agg = uuid.uuid4(), uuid.uuid4()
    now = datetime(2026, 12, 29, 12, 0, tzinfo=UTC)
    fake_conn = _FakeConn(
        rows=[
            (ev1, "grievance", agg, "grievance.submitted", corr, "k1", {"grievance_id": "G1"}),
            (
                ev2,
                "grievance",
                agg,
                "sla.warning",
                corr,
                "k2",
                {"grievance_id": "G2", "_publish_attempts": 1},
            ),
            (ev3, "contractor", agg, "contractor.assigned", corr, "k3", {"assignment_id": "A3"}),
        ]
    )

    @contextmanager
    def _fake_tx(_settings: Settings) -> Iterator[_FakeConn]:
        yield fake_conn

    monkeypatch.setattr(op_mod, "open_backend_service_transaction", _fake_tx)
    sent_triggers: list[dict[str, Any]] = []

    class _FakeN8n:
        is_configured = True

        def dispatch_trigger(self, trigger: dict[str, Any]) -> dict[str, Any]:
            sent_triggers.append(trigger)
            if trigger["event_id"] == "k2":
                raise N8nDispatchError("N8N_WEBHOOK_TEMP_FAILURE", "503", retryable=True)
            if trigger["event_id"] == "k3":
                raise N8nDispatchError("N8N_WEBHOOK_REJECTED", "400", retryable=False)
            return {"status": "accepted"}

    count = OutboxEventPublisher(
        _settings(),
        n8n_client=_FakeN8n(),
        worker_id="w-test-1",  # type: ignore[arg-type]
    ).publish_batch(now=now)
    assert count == 1
    assert len(fake_conn.claim_updates) == 3
    for tr in sent_triggers:
        assert "recipient" not in tr and "email" not in tr and "phone" not in tr

    # Final updates are fenced by _lease_owner = 'w-test-1'
    by_id = {u[3]: (u[0], json.loads(u[1]), u[4]) for u in fake_conn.final_updates}
    assert by_id[ev1][0] == "PUBLISHED" and by_id[ev1][2] == "w-test-1"
    assert "_lease_owner" not in by_id[ev1][1]
    assert by_id[ev2][0] == "PENDING"
    assert by_id[ev2][1]["_publish_attempts"] == 2
    assert (
        by_id[ev2][1]["_next_retry_at"]
        == (now + timedelta(seconds=_compute_backoff_seconds(2))).isoformat()
    )
    assert by_id[ev3][0] == "FAILED"


def test_outbox_publisher_handles_missing_privileges_gracefully(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    @contextmanager
    def _deny_tx(_settings: Settings) -> Iterator[_FakeConn]:
        raise errors.InsufficientPrivilege("permission denied")
        yield _FakeConn()  # pragma: no cover

    monkeypatch.setattr(op_mod, "open_backend_service_transaction", _deny_tx)
    assert OutboxEventPublisher(_settings()).publish_batch() == 0


def test_signed_webhook_hmac_verification_and_fail_closed(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    # Missing HMAC secret MUST fail closed
    client_no_sec = N8nWebhookClient(_settings(n8n_webhook_secret=""))
    with pytest.raises(N8nDispatchError) as exc_sec:
        client_no_sec.dispatch_trigger({"event_id": "e1", "correlation_id": "c1"})
    assert exc_sec.value.code == "N8N_WEBHOOK_SECRET_UNCONFIGURED"

    # Insecure http:// webhook in production MUST fail closed
    client_http = N8nWebhookClient(
        _settings(app_env="production", n8n_webhook_url="http://api.loksuno.test/hook")
    )
    with pytest.raises(N8nDispatchError) as exc_url:
        client_http.dispatch_trigger({"event_id": "e2", "correlation_id": "c2"})
    assert exc_url.value.code == "N8N_WEBHOOK_INSECURE_URL"

    # Mocked receiver verifies X-LokSuno-Signature HMAC-SHA256
    secret = "test-webhook-secret-123456"

    def _receiver_post(
        _url: str, *, content: bytes, headers: dict[str, str], timeout: float
    ) -> httpx.Response:
        sig_hdr = headers["X-LokSuno-Signature"]
        parts = dict(item.split("=", 1) for item in sig_hdr.split(","))
        expected = hmac.new(
            secret.encode("utf-8"),
            f"{parts['t']}.".encode("ascii") + content,
            hashlib.sha256,
        ).hexdigest()
        assert hmac.compare_digest(expected, parts["v1"])
        assert b"recipient" not in content
        return httpx.Response(202, json={"status": "accepted"})

    monkeypatch.setattr(httpx, "post", _receiver_post)
    res = N8nWebhookClient(_settings(n8n_webhook_secret=secret)).dispatch_trigger(
        {"event_id": "e3", "correlation_id": "c3", "event_type": "grievance.submitted"}
    )
    assert res["status"] == "accepted"


def test_production_config_validation_rejects_local_http_and_sandbox() -> None:
    good = _settings(app_env="production")
    assert validate_production_communications_config(good) == []
    readiness = CommunicationOrchestrationService(good).readiness()
    assert readiness.production_ready is True
    assert readiness.resend_domain_verified is False

    bad = _settings(
        app_env="production",
        public_api_base_url="http://127.0.0.1:8000",
        public_app_base_url="http://localhost:5173",
        n8n_webhook_url="http://n8n.local/webhook",
        n8n_webhook_secret="short",
        geocoding_contact_email="ops@loksuno.example",
        email_delivery_mode="sandbox",
        resend_from_email="alerts@loksuno.local",
    )
    errs = validate_production_communications_config(bad)
    assert any("PUBLIC_API_BASE_URL" in e for e in errs)
    assert any("PUBLIC_APP_BASE_URL" in e for e in errs)
    assert any("N8N_WEBHOOK_URL" in e for e in errs)
    assert any("N8N_WEBHOOK_SECRET" in e for e in errs)
    assert any("GEOCODING_CONTACT_EMAIL" in e for e in errs)
    assert any("EMAIL_DELIVERY_MODE=sandbox" in e for e in errs)
    assert any("RESEND_FROM_EMAIL" in e for e in errs)
    # Never leaks secret values in error messages
    assert "short" not in " ".join(errs)

    with pytest.raises(RuntimeError, match="invalid communications configuration"):
        create_app(settings=bad)


def test_smtp_production_refuses_local_sender_fallback() -> None:
    s = _settings(app_env="production", smtp_host="smtp.example.test", smtp_from_email=None)
    with pytest.raises(NotificationTransportError, match="SMTP_FROM_UNCONFIGURED"):
        SmtpNotificationTransport(s).send_email(
            recipient_email="a@example.test",
            subject="Hi",
            body_text="Hello",
            body_html="<p>Hello</p>",
            idempotency_key="idem-smtp-1",
        )


def test_n8n_delivery_workflows_disable_success_payload_logging() -> None:
    for fname in (
        "02_citizen_email_notifications.json",
        "03_worker_assignment_email.json",
        "04_contractor_communication_orchestrator.json",
        "05_inbound_communication_handler.json",
    ):
        data = json.loads((REPO_ROOT / "n8n" / "workflows" / fname).read_text(encoding="utf-8"))
        assert data["active"] is False
        assert data["settings"]["saveDataSuccessExecution"] == "none", fname


def test_outbox_pg_rollback_stale_lease_and_concurrent_claims() -> None:
    dsn = (os.getenv("ISOLATED_TEST_DATABASE_URL") or "").strip()
    if not dsn:
        pytest.skip("ISOLATED_TEST_DATABASE_URL not set (Docker Desktop engine stopped).")
    assert urlparse(dsn).hostname in {"127.0.0.1", "localhost"}

    tag = uuid.uuid4().hex[:8]
    keys = [
        f"p2-{tag}-rb",
        f"p2-{tag}-c1",
        f"p2-{tag}-c2",
        f"p2-{tag}-stale",
        f"p2-{tag}-active",
        f"p2-{tag}-backoff",
    ]
    corr = uuid.uuid4()
    gid = uuid.uuid4()
    now = datetime.now(UTC)

    try:
        # 1. Rollback & idempotent replay
        with psycopg.connect(dsn, autocommit=False) as conn:
            conn.execute("SAVEPOINT sp_rb")
            emit_domain_event_in_tx(
                conn,
                aggregate_type="grievance",
                aggregate_id=gid,
                event_type="grievance.submitted",
                correlation_id=corr,
                idempotency_key=keys[0],
            )
            conn.execute("ROLLBACK TO SAVEPOINT sp_rb")
            assert (
                conn.execute(
                    "SELECT count(*) FROM app.outbox_events WHERE idempotency_key = %s", (keys[0],)
                ).fetchone()[0]
                == 0
            )
            first = emit_domain_event_in_tx(
                conn,
                aggregate_type="grievance",
                aggregate_id=gid,
                event_type="grievance.submitted",
                correlation_id=corr,
                idempotency_key=keys[1],
            )
            second = emit_domain_event_in_tx(
                conn,
                aggregate_type="grievance",
                aggregate_id=gid,
                event_type="grievance.submitted",
                correlation_id=corr,
                idempotency_key=keys[1],
            )
            assert first is not None and second is None
            emit_domain_event_in_tx(
                conn,
                aggregate_type="grievance",
                aggregate_id=gid,
                event_type="grievance.assigned",
                correlation_id=corr,
                idempotency_key=keys[2],
            )
            emit_domain_event_in_tx(
                conn,
                aggregate_type="grievance",
                aggregate_id=gid,
                event_type="sla.warning",
                correlation_id=corr,
                idempotency_key=keys[3],
                safe_payload={
                    "_lease_owner": "crashed-worker",
                    "_lease_until": (now - timedelta(minutes=5)).isoformat(),
                },
            )
            emit_domain_event_in_tx(
                conn,
                aggregate_type="grievance",
                aggregate_id=gid,
                event_type="sla.warning",
                correlation_id=corr,
                idempotency_key=keys[4],
                safe_payload={
                    "_lease_owner": "live-worker",
                    "_lease_until": (now + timedelta(minutes=5)).isoformat(),
                },
            )
            emit_domain_event_in_tx(
                conn,
                aggregate_type="grievance",
                aggregate_id=gid,
                event_type="sla.escalated",
                correlation_id=corr,
                idempotency_key=keys[5],
                safe_payload={"_next_retry_at": (now + timedelta(minutes=10)).isoformat()},
            )
            conn.commit()

        # 2. Concurrent FOR UPDATE SKIP LOCKED claims on two independent connections
        claim_sql = """
            SELECT idempotency_key
            FROM app.outbox_events
            WHERE delivery_status = 'PENDING'
              AND idempotency_key = ANY(%s)
              AND (
                  safe_payload->>'_next_retry_at' IS NULL
                  OR (safe_payload->>'_next_retry_at')::timestamptz <= %s
              )
              AND (
                  safe_payload->>'_lease_until' IS NULL
                  OR (safe_payload->>'_lease_until')::timestamptz <= %s
              )
            ORDER BY created_at ASC, idempotency_key ASC
            LIMIT 1
            FOR UPDATE SKIP LOCKED
        """
        with (
            psycopg.connect(dsn, autocommit=False) as c1,
            psycopg.connect(dsn, autocommit=False) as c2,
        ):
            r1 = c1.execute(claim_sql, (keys, now, now)).fetchone()
            r2 = c2.execute(claim_sql, (keys, now, now)).fetchone()
            assert r1 is not None and r2 is not None
            assert r1[0] != r2[0], f"Both workers claimed same row: {r1[0]}"
            c1.rollback()
            c2.rollback()

        # 3. Stale lease reclaimed; active lease & future backoff skipped; fenced update enforced
        with psycopg.connect(dsn, autocommit=False) as conn:
            eligible = {
                r[0]
                for r in conn.execute(
                    """
                    SELECT idempotency_key
                    FROM app.outbox_events
                    WHERE delivery_status = 'PENDING'
                      AND idempotency_key = ANY(%s)
                      AND (
                          safe_payload->>'_next_retry_at' IS NULL
                          OR (safe_payload->>'_next_retry_at')::timestamptz <= %s
                      )
                      AND (
                          safe_payload->>'_lease_until' IS NULL
                          OR (safe_payload->>'_lease_until')::timestamptz <= %s
                      )
                    """,
                    (keys, now, now),
                ).fetchall()
            }
            assert keys[3] in eligible, "Stale lease was not reclaimed"
            assert keys[4] not in eligible, "Active lease was improperly reclaimed"
            assert keys[5] not in eligible, "Future backoff row was improperly claimed"
            # Wrong lease owner cannot finalize row
            cur = conn.execute(
                """
                UPDATE app.outbox_events
                SET delivery_status = 'PUBLISHED'
                WHERE idempotency_key = %s AND safe_payload->>'_lease_owner' = 'wrong-worker'
                """,
                (keys[4],),
            )
            assert cur.rowcount == 0
            conn.rollback()
    finally:
        with psycopg.connect(dsn, autocommit=True) as cleanup:
            cleanup.execute(
                "DELETE FROM app.outbox_events WHERE idempotency_key = ANY(%s)", (keys,)
            )
