"""Phase 4A tests: backend-assisted HMAC verification, callbacks, A-K flow & onboarding."""

from __future__ import annotations

import base64
import hashlib
import hmac
import json
import logging
import sys
import time
import urllib.parse
from pathlib import Path

from fastapi import FastAPI
from fastapi.testclient import TestClient

from app.core.config import Settings, get_settings
from app.features.communications.router import (
    get_communication_service,
    internal_router,
    public_router,
)
from app.features.communications.security import sign_n8n_webhook_payload
from app.features.communications.service import CommunicationOrchestrationService

ROOT = Path(__file__).resolve().parents[2]
if str(ROOT / "scripts") not in sys.path:
    sys.path.insert(0, str(ROOT / "scripts"))


def _make_settings() -> Settings:
    return Settings(
        app_env="test",
        database_url="postgresql://postgres:postgres@127.0.0.1:54322/postgres",
        n8n_webhook_secret="super-secret-hmac-key-for-tests-1234",
        communications_internal_token="internal-bearer-token-for-tests-5678",
        communications_action_token_secret="action-token-secret-for-tests-9012",
        twilio_auth_token="twilio-auth-token-for-tests-3456",
        elevenlabs_webhook_secret="elevenlabs-secret-for-tests-7890",
        communication_orchestrator_mode="shadow",
    )


def _make_client(
    settings: Settings | None = None,
) -> tuple[TestClient, CommunicationOrchestrationService]:
    cfg = settings or _make_settings()
    svc = CommunicationOrchestrationService(cfg)
    app = FastAPI()
    app.include_router(internal_router)
    app.include_router(public_router, prefix="/api/v1")
    app.dependency_overrides[get_settings] = lambda: cfg
    app.dependency_overrides[get_communication_service] = lambda: svc
    return TestClient(app), svc


def test_verify_webhook_accepts_valid_replays_same_hash_and_rejects_tamper_and_secrets_in_logs(
    caplog,
) -> None:
    cfg = _make_settings()
    client, _ = _make_client(cfg)
    headers = {"Authorization": f"Bearer {cfg.communications_internal_token}"}

    # Missing internal token -> 401
    raw = json.dumps({"event_id": "evt-hmac-1", "grievance": {"id": "g-1"}}, separators=(",", ":"))
    ts = str(int(time.time()))
    sig = sign_n8n_webhook_payload(
        secret=cfg.n8n_webhook_secret or "",
        raw_body=raw.encode("utf-8"),
        timestamp=ts,
    )
    unauth = client.post(
        "/internal/communications/verify-webhook",
        json={"event_id": "evt-hmac-1", "signature_header": sig, "raw_body": raw},
    )
    assert unauth.status_code == 401

    with caplog.at_level(logging.INFO, logger="loksuno.communications"):
        # Valid first call -> 200 valid=True, duplicate=False
        ok = client.post(
            "/internal/communications/verify-webhook",
            headers=headers,
            json={
                "event_id": "evt-hmac-1",
                "correlation_id": "corr-1",
                "signature_header": sig,
                "raw_body": raw,
            },
        )
        assert ok.status_code == 200
        body = ok.json()
        assert body["valid"] is True and body["duplicate"] is False
        assert body["event_id"] == "evt-hmac-1"
        assert sig not in ok.text
        assert raw not in ok.text

        # Exact same replay -> 200 valid=True, duplicate=True
        dup = client.post(
            "/internal/communications/verify-webhook",
            headers=headers,
            json={
                "event_id": "evt-hmac-1",
                "correlation_id": "corr-1",
                "signature_header": sig,
                "raw_body": raw,
            },
        )
        assert dup.status_code == 200
        assert dup.json()["valid"] is True and dup.json()["duplicate"] is True

        # Same event_id with DIFFERENT payload (validly signed) -> 409 Conflict
        mutated = json.dumps(
            {"event_id": "evt-hmac-1", "grievance": {"id": "g-tampered"}},
            separators=(",", ":"),
        )
        mut_sig = sign_n8n_webhook_payload(
            secret=cfg.n8n_webhook_secret or "",
            raw_body=mutated.encode("utf-8"),
            timestamp=ts,
        )
        conflict = client.post(
            "/internal/communications/verify-webhook",
            headers=headers,
            json={
                "event_id": "evt-hmac-1",
                "correlation_id": "corr-1",
                "signature_header": mut_sig,
                "raw_body": mutated,
            },
        )
        assert conflict.status_code == 409

    # Wrong signature / malformed / stale -> 401
    for bad_sig in ("", "malformed", f"t={ts},v1=" + "0" * 64, f"t={int(ts) - 600},v1=" + "a" * 64):
        res = client.post(
            "/internal/communications/verify-webhook",
            headers=headers,
            json={"event_id": "evt-hmac-bad", "signature_header": bad_sig, "raw_body": raw},
        )
        assert res.status_code == 401 or res.status_code == 422

    # Ensure logs never leaked raw secret, signature, or body
    log_text = caplog.text
    assert (cfg.n8n_webhook_secret or "") not in log_text
    assert sig not in log_text
    assert raw not in log_text


def test_elevenlabs_and_twilio_callbacks_enforce_signatures() -> None:
    cfg = _make_settings()
    client, _ = _make_client(cfg)

    # ElevenLabs unsigned -> 401
    el_body = json.dumps(
        {
            "assignment_id": "asg-1",
            "conversation_id": "conv-1",
            "result": "ACCEPTED",
            "explicit_confirmation": True,
        }
    ).encode("utf-8")
    assert (
        client.post(
            "/api/v1/communications/webhooks/elevenlabs/decision",
            content=el_body,
            headers={"Content-Type": "application/json"},
        ).status_code
        == 401
    )

    # ElevenLabs valid HMAC-SHA256 signature -> 200
    ts = str(int(time.time()))
    el_mac = hmac.new(
        (cfg.elevenlabs_webhook_secret or "").encode("utf-8"),
        f"{ts}.".encode("ascii") + el_body,
        hashlib.sha256,
    ).hexdigest()
    el_ok = client.post(
        "/api/v1/communications/webhooks/elevenlabs/post-call",
        content=el_body,
        headers={
            "Content-Type": "application/json",
            "ElevenLabs-Signature": f"t={ts},v0={el_mac}",
        },
    )
    assert el_ok.status_code == 200

    # ElevenLabs stale timestamp -> 401
    stale_ts = str(int(time.time()) - 600)
    stale_mac = hmac.new(
        (cfg.elevenlabs_webhook_secret or "").encode("utf-8"),
        f"{stale_ts}.".encode("ascii") + el_body,
        hashlib.sha256,
    ).hexdigest()
    assert (
        client.post(
            "/api/v1/communications/webhooks/elevenlabs/decision",
            content=el_body,
            headers={
                "Content-Type": "application/json",
                "ElevenLabs-Signature": f"t={stale_ts},v0={stale_mac}",
            },
        ).status_code
        == 401
    )

    # Twilio unsigned -> 401
    tw_params = {"MessageSid": "SM123", "MessageStatus": "delivered"}
    assert (
        client.post(
            "/api/v1/communications/webhooks/twilio/status",
            content=urllib.parse.urlencode(tw_params),
            headers={"Content-Type": "application/x-www-form-urlencoded"},
        ).status_code
        == 401
    )

    # Twilio valid HMAC-SHA1 signature -> 200
    cb_url = "http://testserver/api/v1/communications/webhooks/twilio/status"
    signed_data = cb_url + "".join(f"{k}{tw_params[k]}" for k in sorted(tw_params))
    tw_sig = base64.b64encode(
        hmac.new(
            (cfg.twilio_auth_token or "").encode("utf-8"),
            signed_data.encode("utf-8"),
            hashlib.sha1,
        ).digest()
    ).decode("ascii")
    tw_ok = client.post(
        "/api/v1/communications/webhooks/twilio/status",
        content=urllib.parse.urlencode(tw_params),
        headers={
            "Content-Type": "application/x-www-form-urlencoded",
            "X-Twilio-Signature": tw_sig,
        },
    )
    assert tw_ok.status_code == 200
    assert tw_ok.json()["delivery_status"] == "DELIVERED"


def test_department_onboarding_validator_rules() -> None:
    from validate_department_onboarding import validate_rows

    valid_row = {
        "source_department_id": "DEPT-101",
        "department_name": "Municipal Water Supply",
        "jurisdiction_code": "NAG-WEST",
        "official_email": "water.desk@municipal.gov.in",
        "contact_owner_name": "Nodal Officer",
        "verification_evidence_ref": "LETTER-2026-04",
        "mailbox_mode": "gmail_oauth",
        "notification_policy_approved": "true",
        "is_real_contact": "true",
        "approved_by_admin_ref": "ADMIN-1",
        "approved_at_iso": "2026-12-29T10:00:00Z",
    }
    assert validate_rows([valid_row]) == []

    # Reject demo/placeholder domain and is_real_contact=false
    bad_demo = {**valid_row, "official_email": "water@dept.example", "is_real_contact": "false"}
    errs = validate_rows([bad_demo])
    assert any("placeholder" in e or "demo" in e for e in errs)
    assert any("is_real_contact" in e for e in errs)

    # Reject duplicate department ID
    assert any("duplicate" in e for e in validate_rows([valid_row, valid_row]))


def test_postgres_record_verified_webhook_durable_idempotency_and_conflict(monkeypatch) -> None:
    import contextlib
    import os
    import uuid
    from urllib.parse import urlparse

    import psycopg
    import pytest

    import app.features.communications.postgres_repository as pg_repo_mod
    from app.features.communications.n8n_client import EventPayloadConflictError

    dsn = (os.getenv("ISOLATED_TEST_DATABASE_URL") or "").strip()
    if not dsn:
        pytest.skip("ISOLATED_TEST_DATABASE_URL not set.")
    host = (urlparse(dsn).hostname or "").lower()
    assert host in {"127.0.0.1", "localhost"}, f"Refusing non-local DB host={host!r}"

    evt_id = f"phase4a-hmac-{uuid.uuid4().hex[:12]}"
    hash_a = "a" * 64
    hash_b = "b" * 64
    with psycopg.connect(dsn, autocommit=False, connect_timeout=5) as conn:
        try:

            @contextlib.contextmanager
            def _tx(_settings):
                yield conn

            monkeypatch.setattr(pg_repo_mod, "open_backend_service_transaction", _tx)
            repo = pg_repo_mod.PostgresCommunicationRepository(
                Settings(app_env="development", database_url=dsn)
            )
            assert (
                repo.record_verified_webhook(
                    event_id=evt_id, body_sha256=hash_a, verified_timestamp=int(time.time())
                )
                is False
            )
            assert (
                repo.record_verified_webhook(
                    event_id=evt_id, body_sha256=hash_a, verified_timestamp=int(time.time())
                )
                is True
            )
            with pytest.raises(EventPayloadConflictError):
                repo.record_verified_webhook(
                    event_id=evt_id, body_sha256=hash_b, verified_timestamp=int(time.time())
                )
        finally:
            conn.rollback()

