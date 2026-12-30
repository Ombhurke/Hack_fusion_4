"""Phase 4B isolated staging integration verification (local Postgres + FastAPI + n8n JS).

Executes ONLY against local isolated Supabase Postgres (127.0.0.1:54322) and
exported STAGING workflow definitions — never touches hosted production Supabase,
canonical n8n workflows, or real email/WhatsApp/voice providers.
"""

from __future__ import annotations

import contextlib
import json
import os
import shutil
import subprocess
import time
import uuid
from pathlib import Path
from urllib.parse import urlparse

import psycopg
import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient

import app.features.communications.postgres_repository as pg_repo_mod
from app.core.config import Settings, get_settings
from app.features.communications.outbox_publisher import emit_domain_event_in_tx
from app.features.communications.router import (
    get_communication_service,
    internal_router,
    public_router,
)
from app.features.communications.security import sign_n8n_webhook_payload
from app.features.communications.service import CommunicationOrchestrationService

ROOT = Path(__file__).resolve().parents[2]
AUDIT_FILE = ROOT / "n8n" / "backups" / "phase4b" / "_phase4b_cloud_audit.json"
STAGING_EXPORTS = ROOT / "n8n" / "backups" / "phase4b" / "_staging_exports.json"


def _local_dsn() -> str:
    dsn = (os.getenv("ISOLATED_TEST_DATABASE_URL") or "").strip()
    if not dsn:
        pytest.skip("ISOLATED_TEST_DATABASE_URL not set.")
    host = (urlparse(dsn).hostname or "").lower()
    assert host in {"127.0.0.1", "localhost"}, f"Refusing non-local DB host={host!r}"
    return dsn


def _run_js(js_code: str, input_json: dict) -> dict:
    node_bin = shutil.which("node")
    if not node_bin:
        pytest.skip("Node.js unavailable")
    harness = (
        f"const _in = {json.dumps(input_json)};\n"
        "const $input = { first: () => ({ json: _in }) };\n"
        f"const out = (() => {{\n{js_code}\n}})();\n"
        "console.log(JSON.stringify(out[0].json));\n"
    )
    proc = subprocess.run([node_bin, "-e", harness], capture_output=True, text=True, timeout=10)
    assert proc.returncode == 0, proc.stderr
    return json.loads(proc.stdout.strip().splitlines()[-1])


def test_staging_and_canonical_n8n_cloud_isolation() -> None:
    assert AUDIT_FILE.exists(), "Run Phase 4B cloud audit first"
    audit = json.loads(AUDIT_FILE.read_text(encoding="utf-8"))
    assert audit["canonical_count"] == 12
    assert audit["staging_count"] == 7
    assert audit["active_wfs"] == []
    assert audit["cross_leaks"] == []
    assert audit["real_provider_in_staging"] == []
    assert audit["compat_issues"] == []
    for wf in audit["staging_workflows"]:
        assert wf["active"] is False
        assert wf["pub_status"] == "not_published"
        assert wf["save_ok"] == "none"
        assert wf["save_err"] == "none"


def test_local_staging_db_force_rls_and_least_privilege_invariants() -> None:
    dsn = _local_dsn()
    with psycopg.connect(dsn, connect_timeout=5) as conn:
        total, forced = conn.execute(
            """
            SELECT count(*), count(*) FILTER (WHERE c.relforcerowsecurity)
            FROM pg_class c JOIN pg_namespace n ON n.oid = c.relnamespace
            WHERE n.nspname = 'app' AND c.relkind = 'r'
            """
        ).fetchone()
        assert total >= 140 and total == forced
        rolsuper, rolbypass = conn.execute(
            "SELECT rolsuper, rolbypassrls FROM pg_roles WHERE rolname = 'loksuno_service_worker'"
        ).fetchone()
        assert rolsuper is False and rolbypass is False
        secdef, anon_ex, auth_ex, worker_ex = conn.execute(
            """
            SELECT p.prosecdef,
                   has_function_privilege('anon', p.oid, 'EXECUTE'),
                   has_function_privilege('authenticated', p.oid, 'EXECUTE'),
                   has_function_privilege('loksuno_service_worker', p.oid, 'EXECUTE')
            FROM pg_proc p JOIN pg_namespace n ON n.oid = p.pronamespace
            WHERE n.nspname = 'app' AND p.proname = 'resolve_notification_contact'
            """
        ).fetchone()
        assert secdef is True and anon_ex is False and auth_ex is False and worker_ex is True


def test_end_to_end_synthetic_staging_pipeline_a_to_k(monkeypatch: pytest.MonkeyPatch) -> None:
    dsn = _local_dsn()
    assert STAGING_EXPORTS.exists()
    staging_wfs = {w["name"]: w for w in json.loads(STAGING_EXPORTS.read_text(encoding="utf-8"))}

    disp_js = next(
        n["parameters"]["jsCode"]
        for n in staging_wfs["STAGING - HackFusion Communications Dispatcher"]["nodes"]
        if n["name"] == "Validate Staging HMAC Format & Strip PII"
    )
    resend_js = next(
        n["parameters"]["jsCode"]
        for n in staging_wfs["STAGING - LokSuno - Resend Email Delivery"]["nodes"]
        if n["name"] == "Staging Sandbox Email Suppressor"
    )
    wa_js = next(
        n["parameters"]["jsCode"]
        for n in staging_wfs["STAGING - LokSuno - WhatsApp Delivery"]["nodes"]
        if n["name"] == "Staging Sandbox WhatsApp Suppressor"
    )
    voice_js = next(
        n["parameters"]["jsCode"]
        for n in staging_wfs["STAGING - LokSuno - Phone & AI Voice Delivery"]["nodes"]
        if n["name"] == "Staging Sandbox Voice Suppressor"
    )

    cfg = Settings(
        app_env="development",
        database_url=dsn,
        n8n_webhook_secret="staging-hmac-secret-value-for-e2e-test-1234",
        communications_internal_token="staging-internal-token-for-e2e-test-5678",
        communications_action_token_secret="staging-action-secret-for-e2e-test-9012",
        communication_orchestrator_mode="shadow",
        email_delivery_mode="sandbox",
    )

    with psycopg.connect(dsn, autocommit=False, connect_timeout=5) as conn:
        try:

            @contextlib.contextmanager
            def _tx(_settings):
                yield conn

            monkeypatch.setattr(pg_repo_mod, "open_backend_service_transaction", _tx)

            # A. Emit synthetic domain event inside owning DB transaction
            agg_id = uuid.uuid4()
            corr_id = uuid.uuid4()
            evt_key = f"staging-e2e-{uuid.uuid4().hex[:10]}"
            row_id = emit_domain_event_in_tx(
                conn,
                aggregate_type="grievance",
                aggregate_id=agg_id,
                event_type="grievance.submitted",
                correlation_id=corr_id,
                idempotency_key=evt_key,
                safe_payload={"grievance_id": str(agg_id), "audience": "citizen"},
            )
            assert row_id is not None

            # B–C. Sign minimal PII-free outbound webhook payload
            raw_obj = {
                "event_id": evt_key,
                "event_type": "citizen.acknowledgement",
                "recipient_type": "citizen",
                "correlation_id": str(corr_id),
                "grievance": {"id": str(agg_id), "description": "secret text"},
                "recipient": {"email": "synthetic@example.invalid"},
            }
            raw_str = json.dumps(raw_obj, separators=(",", ":"))
            sig = sign_n8n_webhook_payload(
                secret=cfg.n8n_webhook_secret or "",
                raw_body=raw_str.encode("utf-8"),
                timestamp=str(int(time.time())),
            )

            # D. Staging dispatcher JS strips PII and prepares backend verification payload
            disp_out = _run_js(
                disp_js,
                {"headers": {"x-loksuno-signature": sig}, "body": raw_obj, "rawBody": raw_str},
            )
            assert disp_out["valid"] is True
            assert "recipient" not in disp_out["body"]
            assert "description" not in disp_out["body"]["grievance"]

            # E. Real FastAPI + Postgres durable HMAC verifier (valid / replay / 409 tamper)
            repo = pg_repo_mod.PostgresCommunicationRepository(cfg)
            svc = CommunicationOrchestrationService(cfg, repository=repo)
            app = FastAPI()
            app.include_router(internal_router)
            app.include_router(public_router, prefix="/api/v1")
            app.dependency_overrides[get_settings] = lambda: cfg
            app.dependency_overrides[get_communication_service] = lambda: svc
            client = TestClient(app)
            hdrs = {"Authorization": f"Bearer {cfg.communications_internal_token}"}

            v1 = client.post(
                "/internal/communications/verify-webhook",
                headers=hdrs,
                json=disp_out["verify_payload"],
            )
            assert (
                v1.status_code == 200
                and v1.json()["valid"] is True
                and v1.json()["duplicate"] is False
            )

            v2 = client.post(
                "/internal/communications/verify-webhook",
                headers=hdrs,
                json=disp_out["verify_payload"],
            )
            assert v2.status_code == 200 and v2.json()["duplicate"] is True

            tampered_body = json.dumps({**raw_obj, "event_type": "tampered"}, separators=(",", ":"))
            tampered_sig = sign_n8n_webhook_payload(
                secret=cfg.n8n_webhook_secret or "",
                raw_body=tampered_body.encode("utf-8"),
                timestamp=str(int(time.time())),
            )
            v3 = client.post(
                "/internal/communications/verify-webhook",
                headers=hdrs,
                json={
                    **disp_out["verify_payload"],
                    "signature_header": tampered_sig,
                    "raw_body": tampered_body,
                },
            )
            assert v3.status_code == 409

            # H–I. All staging channel suppressors refuse real sends; voice blocks citizens
            assert (
                _run_js(resend_js, {"to": "synthetic@example.invalid", "event_id": evt_key})[
                    "status"
                ]
                == "sandbox_suppressed"
            )
            assert (
                _run_js(wa_js, {"allowed": True, "whatsapp_opt_in": True, "event_id": evt_key})[
                    "status"
                ]
                == "sandbox_suppressed"
            )
            assert (
                _run_js(voice_js, {"audience": "citizen", "allowed": True})["status"]
                == "blocked_citizen_voice_forbidden"
            )
            assert (
                _run_js(voice_js, {"audience": "contractor", "allowed": True})["status"]
                == "sandbox_suppressed"
            )

            # Verify readiness endpoint exposes zero secrets
            ready = client.get("/api/v1/communications/readiness")
            assert ready.status_code == 200
            assert (cfg.n8n_webhook_secret or "") not in ready.text
            assert (cfg.communications_internal_token or "") not in ready.text
        finally:
            conn.rollback()
