# Phase 4A — Sandbox Integration & Isolated Database Verification Report

Date: `2026-12-29`

## 1. Test Execution Results (Zero Failures, Zero Skips)

Environment: `ISOLATED_TEST_DATABASE_URL=postgresql://postgres:postgres@127.0.0.1:54322/postgres` (strictly local Docker Supabase PostgreSQL 17 — zero hosted production DB access).

| Tool / Suite | Result |
|---|---|
| `ruff check` (`communications/`, `test_phase4a_hmac_and_onboarding.py`, `test_phase3_n8n_workflows.py`, `validate_department_onboarding.py`) | **`All checks passed!`** |
| `pytest` (all **10** suites: `test_phase4a_hmac_and_onboarding.py`, `test_phase3_n8n_workflows.py`, `test_n8n_communications.py`, `test_phase2_outbox_and_resend.py`, `test_recipient_resolver.py`, `test_governance_auth_expiry.py`, `test_i3_notifications.py`, `test_phase1a_rls_and_migrations.py`, `test_phase1b_rls_and_migrations.py`, `test_postgres_comms_integration.py`) | **`66 passed, 0 failed, 0 skipped, 1 warning`** in `11.34s` |
| Independent n8n Cloud MCP re-audit (`inspect_and_sync_phase3.py`) | **`12/12 clean`, `COMPAT_ISSUES=[]`, `findings=[]`, `smtp=False`, `active=false`, `not_published`** |

*(The single warning is upstream FastAPI `opentelemetry._logs` deprecation.)*

## 2. Previously Skipped PostgreSQL Tests — Now Verified Green

All 4 previously skipped database integration tests ran against `127.0.0.1:54322` and passed:
- Phase 1A migration, RLS, and `resolve_notification_contact` permission tests (`test_phase1a_rls_and_migrations.py`).
- Phase 1B 28-table `FORCE ROW LEVEL SECURITY` regression suite (`test_phase1b_rls_and_migrations.py`).
- Phase 2 outbox claiming, lease recovery, and Postgres recipient resolver integration tests (`test_phase2_outbox_and_resend.py`, `test_postgres_comms_integration.py`).
- Phase 4A durable HMAC verification idempotency + payload-hash conflict test (`test_postgres_record_verified_webhook_durable_idempotency_and_conflict`).

## 3. End-to-End Flow A–K Verification Status

| Step | Component | Verified Status |
|---|---|---|
| A | Synthetic domain event creation | **Mock-tested** (`test_phase2_outbox_and_resend.py`); **Gap:** core grievance/assignment/status writes do not yet call `emit_domain_event_in_tx()` |
| B | Outbox claiming (`FOR UPDATE SKIP LOCKED`, backoff, lease) | **Isolated-DB tested** (`127.0.0.1:54322`) |
| C | Outbound HMAC-SHA256 signing (`X-LokSuno-Signature`) | **Unit/mock-tested** |
| D | n8n dispatcher ingress (`00`, `qPvOXdIZInnHtfsI`) | **JS-executed sandbox tested** + **Saved in n8n Cloud (inactive)** |
| E | Backend-assisted HMAC verification (`/internal/communications/verify-webhook`) | **Unit + Isolated-DB tested** (`200 valid`, `200 duplicate`, `409 tamper`, `401 invalid/stale`); **Cloud-to-backend blocked** on public HTTPS URL |
| F | Router (`01`, `2U55qHY1Tj05dw8Q`) | **JS-executed sandbox tested** + **Saved in n8n Cloud (inactive)** |
| G | Backend recipient resolver (`resolve-dispatch`) | **Isolated-DB tested** (citizen, consent granted/revoked/missing, officer expiry, field delegation, contractor) |
| H–I | Channel workflows (`07` Resend, `08` WhatsApp, `09` Voice) | **JS-executed sandbox tested** — all default to `sandbox_suppressed`; real provider delivery **not run** |
| J–K | Delivery status & correlation ID persistence | **Unit/contract-tested** (`SENT`/`FAILED` only); live Cloud callback **blocked** on public HTTPS URL |

## 4. Callback Signature Verification

- **ElevenLabs** (`/api/v1/communications/webhooks/elevenlabs/decision` and `/post-call`): verified valid HMAC-SHA256 `ElevenLabs-Signature` (`200`), missing signature (`401`), and stale timestamp (`401`).
- **Twilio** (`/api/v1/communications/webhooks/twilio/status`): verified valid HMAC-SHA1 `X-Twilio-Signature` (`200`, `DELIVERED`) and missing signature (`401`).
- **Department Onboarding Validator** (`scripts/validate_department_onboarding.py`): verified valid row accepted, demo/placeholder domain rejected, `is_real_contact=false` rejected, duplicate ID rejected.

## 5. Staging & Production Safety

- **No separate staging Supabase or hosting environment exists yet.** Hosted production Supabase was NOT touched, and `COMMUNICATION_ORCHESTRATOR_MODE` remains `python`.
- **Zero real emails, WhatsApp messages, or outbound voice calls were sent.**
