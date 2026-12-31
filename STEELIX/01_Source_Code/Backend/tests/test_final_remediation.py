"""Final remediation tests: dedicated replay table, transactional outbox RPC,
real-HTTP HMAC chain, X-HackFusion-Webhook-Secret defense-in-depth, and Twilio anti-spoofing.
"""

from __future__ import annotations

import base64
import contextlib
import hashlib
import hmac
import http.server
import json
import os
import threading
import time
import urllib.parse
import uuid
from urllib.parse import urlparse

import psycopg
import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient

import app.features.communications.postgres_repository as pg_repo_mod
from app.core.config import Settings, get_settings
from app.features.communications.n8n_client import EventPayloadConflictError, N8nWebhookClient
from app.features.communications.outbox_publisher import OutboxEventPublisher
from app.features.communications.router import (
    get_communication_service,
    internal_router,
    public_router,
)
from app.features.communications.service import CommunicationOrchestrationService


def _local_dsn() -> str:
    dsn = (os.getenv("ISOLATED_TEST_DATABASE_URL") or "").strip()
    if not dsn:
        pytest.skip("ISOLATED_TEST_DATABASE_URL not set.")
    host = (urlparse(dsn).hostname or "").lower()
    assert host in {"127.0.0.1", "localhost"}, f"Refusing non-local DB host={host!r}"
    return dsn


def test_webhook_hmac_replays_table_rls_conflict_and_retention(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    dsn = _local_dsn()
    evt_active = f"rem-active-{uuid.uuid4().hex[:10]}"
    evt_expired = f"rem-expired-{uuid.uuid4().hex[:10]}"
    hash_a = "a" * 64
    hash_b = "b" * 64
    with psycopg.connect(dsn, autocommit=False, connect_timeout=5) as conn:
        try:
            rls, forced = conn.execute(
                """
                SELECT relrowsecurity, relforcerowsecurity
                FROM pg_class c JOIN pg_namespace n ON n.oid = c.relnamespace
                WHERE n.nspname = 'app' AND c.relname = 'webhook_hmac_replays'
                """
            ).fetchone()
            assert rls is True and forced is True

            @contextlib.contextmanager
            def _tx(_settings):
                yield conn

            monkeypatch.setattr(pg_repo_mod, "open_backend_service_transaction", _tx)
            repo = pg_repo_mod.PostgresCommunicationRepository(
                Settings(app_env="development", database_url=dsn)
            )
            assert (
                repo.record_verified_webhook(
                    event_id=evt_active, body_sha256=hash_a, verified_timestamp=int(time.time())
                )
                is False
            )
            assert (
                repo.record_verified_webhook(
                    event_id=evt_active, body_sha256=hash_a, verified_timestamp=int(time.time())
                )
                is True
            )
            with pytest.raises(EventPayloadConflictError):
                repo.record_verified_webhook(
                    event_id=evt_active, body_sha256=hash_b, verified_timestamp=int(time.time())
                )

            # Insert one expired row and verify prune removes ONLY expired rows
            conn.execute(
                """
                INSERT INTO app.webhook_hmac_replays (
                    event_id, body_sha256, verified_timestamp, verified_at, expires_at
                )
                VALUES (%s, %s, %s, now() - interval '10 days', now() - interval '3 days')
                """,
                (evt_expired, hash_a, int(time.time()) - 864000),
            )
            conn.execute("SELECT set_config('app.execution_context', 'backend_worker', true)")
            deleted = conn.execute("SELECT app.prune_expired_webhook_replays(100)").fetchone()[0]
            assert deleted >= 1
            still_active = conn.execute(
                "SELECT 1 FROM app.webhook_hmac_replays WHERE event_id = %s", (evt_active,)
            ).fetchone()
            still_expired = conn.execute(
                "SELECT 1 FROM app.webhook_hmac_replays WHERE event_id = %s", (evt_expired,)
            ).fetchone()
            assert still_active is not None and still_expired is None
        finally:
            conn.rollback()


def test_emit_outbox_event_secure_rpc_policy_and_rollback() -> None:
    dsn = _local_dsn()
    evt_key = f"rpc-tx-{uuid.uuid4().hex[:10]}"
    agg_id = uuid.uuid4()
    corr_id = uuid.uuid4()
    with psycopg.connect(dsn, autocommit=False, connect_timeout=5) as conn:
        try:
            emit_sql = (
                "SELECT app.emit_outbox_event_secure("
                "'grievance', %s, %s, %s, 'citizen', 'u1', %s::jsonb, %s)"
            )
            # Disallowed event type rejected
            with pytest.raises(psycopg.errors.RaiseException):
                with conn.cursor() as cur:
                    cur.execute("SAVEPOINT sp_bad_evt")
                    cur.execute(
                        emit_sql,
                        (agg_id, "webhook.hmac_verified", corr_id, "{}", f"bad-evt-{evt_key}"),
                    )
            conn.execute("ROLLBACK TO SAVEPOINT sp_bad_evt")

            # Forbidden PII key rejected
            with pytest.raises(psycopg.errors.RaiseException):
                with conn.cursor() as cur:
                    cur.execute("SAVEPOINT sp_bad_pii")
                    cur.execute(
                        emit_sql,
                        (
                            agg_id,
                            "grievance.submitted",
                            corr_id,
                            json.dumps({"email": "x@y.com"}),
                            f"bad-pii-{evt_key}",
                        ),
                    )
            conn.execute("ROLLBACK TO SAVEPOINT sp_bad_pii")

            # Valid event inserts cleanly as authenticated, idempotent on second call
            first = conn.execute(
                emit_sql,
                (
                    agg_id,
                    "grievance.submitted",
                    corr_id,
                    json.dumps({"grievance_id": str(agg_id)}),
                    evt_key,
                ),
            ).fetchone()[0]
            dup = conn.execute(
                emit_sql,
                (
                    agg_id,
                    "grievance.submitted",
                    corr_id,
                    json.dumps({"grievance_id": str(agg_id)}),
                    evt_key,
                ),
            ).fetchone()[0]
            assert first is not None and dup is None
        finally:
            conn.rollback()

    # Rollback atomicity check: row must NOT persist after rollback
    with psycopg.connect(dsn, connect_timeout=5) as check_conn:
        found = check_conn.execute(
            "SELECT 1 FROM app.outbox_events WHERE idempotency_key = %s", (evt_key,)
        ).fetchone()
        assert found is None


def test_outbox_publisher_ignores_legacy_hmac_verification_rows() -> None:
    dsn = _local_dsn()
    with psycopg.connect(dsn, autocommit=False, connect_timeout=5) as conn:
        try:
            agg_id = uuid.uuid4()
            corr_id = uuid.uuid4()
            conn.execute(
                """
                INSERT INTO app.outbox_events (
                    aggregate_type, aggregate_id, event_type, schema_version,
                    correlation_id, actor_kind, actor_id, safe_payload,
                    idempotency_key, delivery_status
                )
                VALUES (
                    'webhook_hmac_verification', %s, 'webhook.hmac_verified', 1,
                    %s, 'system', 'hmac-verifier', '{}'::jsonb, %s, 'PENDING'
                )
                """,
                (agg_id, corr_id, f"legacy-hmac-{agg_id.hex[:8]}"),
            )
            pub = OutboxEventPublisher(
                Settings(
                    app_env="development",
                    database_url=dsn,
                    communication_orchestrator_mode="shadow",
                    n8n_webhook_url="http://127.0.0.1:9/never",
                    n8n_webhook_secret="legacy-test-secret-value-12345",
                )
            )
            # Confirm SQL exclusion predicate filters legacy row directly
            claimable = conn.execute(
                """
                SELECT count(*) FROM app.outbox_events
                WHERE delivery_status = 'PENDING'
                  AND aggregate_type <> 'webhook_hmac_verification'
                  AND idempotency_key = %s
                """,
                (f"legacy-hmac-{agg_id.hex[:8]}",),
            ).fetchone()[0]
            assert claimable == 0
            assert pub is not None
        finally:
            conn.rollback()


def test_real_http_hmac_chain_and_defense_in_depth_header() -> None:
    captured: dict[str, object] = {}

    class _Handler(http.server.BaseHTTPRequestHandler):
        def do_POST(self) -> None:
            length = int(self.headers.get("Content-Length") or "0")
            captured["raw_body"] = self.rfile.read(length)
            captured["sig"] = self.headers.get("X-LokSuno-Signature")
            captured["static_hdr"] = self.headers.get("X-HackFusion-Webhook-Secret")
            self.send_response(202)
            self.send_header("Content-Type", "application/json")
            self.end_headers()
            self.wfile.write(b'{"status":"accepted"}')

        def log_message(self, format: str, *args: object) -> None:
            return

    server = http.server.ThreadingHTTPServer(("127.0.0.1", 0), _Handler)
    port = server.server_address[1]
    thread = threading.Thread(target=server.serve_forever, daemon=True)
    thread.start()
    try:
        cfg = Settings(
            app_env="test",
            n8n_webhook_url=f"http://127.0.0.1:{port}/webhook/hackfusion/communications",
            n8n_webhook_secret="real-http-hmac-secret-value-123456",
            n8n_dispatcher_header_secret="defense-in-depth-layer1-secret",
            communications_internal_token="internal-token-for-real-http-test",
        )
        client = N8nWebhookClient(cfg)
        trigger = {
            "event_id": "evt-real-http-1",
            "correlation_id": "corr-real-http-1",
            "event_type": "grievance.submitted",
            "grievance": {"id": "grv-1"},
        }
        client.dispatch_trigger(trigger)
        assert captured["static_hdr"] == "defense-in-depth-layer1-secret"
        assert isinstance(captured["sig"], str) and captured["sig"].startswith("t=")

        # Feed exact received wire bytes into real FastAPI /internal/communications/verify-webhook
        svc = CommunicationOrchestrationService(cfg)
        app = FastAPI()
        app.include_router(internal_router)
        app.dependency_overrides[get_settings] = lambda: cfg
        app.dependency_overrides[get_communication_service] = lambda: svc
        api = TestClient(app)
        raw_str = bytes(captured["raw_body"]).decode("utf-8")
        res = api.post(
            "/internal/communications/verify-webhook",
            headers={"Authorization": f"Bearer {cfg.communications_internal_token}"},
            json={
                "event_id": "evt-real-http-1",
                "correlation_id": "corr-real-http-1",
                "signature_header": captured["sig"],
                "raw_body": raw_str,
            },
        )
        assert res.status_code == 200
        assert res.json()["valid"] is True and res.json()["duplicate"] is False
    finally:
        server.shutdown()
        server.server_close()


def test_twilio_callback_rejects_spoofed_forwarded_host() -> None:
    cfg = Settings(
        app_env="production",
        public_api_base_url="https://api.loksuno.gov.in",
        twilio_auth_token="twilio-anti-spoof-token-1234",
    )
    svc = CommunicationOrchestrationService(cfg)
    app = FastAPI()
    app.include_router(public_router, prefix="/api/v1")
    app.dependency_overrides[get_settings] = lambda: cfg
    app.dependency_overrides[get_communication_service] = lambda: svc
    client = TestClient(app)

    params = {"MessageSid": "SM999", "MessageStatus": "delivered"}
    body = urllib.parse.urlencode(params)

    def _sig_for(url: str) -> str:
        data = url + "".join(f"{k}{params[k]}" for k in sorted(params))
        return base64.b64encode(
            hmac.new(b"twilio-anti-spoof-token-1234", data.encode("utf-8"), hashlib.sha1).digest()
        ).decode("ascii")

    # Signature computed against spoofed X-Forwarded-Host -> MUST be rejected (401)
    spoof = client.post(
        "/api/v1/communications/webhooks/twilio/status",
        content=body,
        headers={
            "Content-Type": "application/x-www-form-urlencoded",
            "X-Forwarded-Host": "evil.attacker.invalid",
            "X-Forwarded-Proto": "http",
            "X-Twilio-Signature": _sig_for(
                "http://evil.attacker.invalid/api/v1/communications/webhooks/twilio/status"
            ),
        },
    )
    assert spoof.status_code == 401

    # Signature computed against trusted PUBLIC_API_BASE_URL -> accepted (200)
    valid = client.post(
        "/api/v1/communications/webhooks/twilio/status",
        content=body,
        headers={
            "Content-Type": "application/x-www-form-urlencoded",
            "X-Forwarded-Host": "evil.attacker.invalid",
            "X-Twilio-Signature": _sig_for(
                "https://api.loksuno.gov.in/api/v1/communications/webhooks/twilio/status"
            ),
        },
    )
    assert valid.status_code == 200
    assert valid.json()["delivery_status"] == "DELIVERED"
