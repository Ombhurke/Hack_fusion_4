# Phase 4B — End-to-End Staging Integration Test Report

Date: `2026-12-29`

## 1. Automated Suite Summary (Local Isolated Postgres `127.0.0.1:54322` + Node.js `v22.18.0`)

Suites executed (all **11** files):
- `test_phase4b_staging_e2e.py`
- `test_phase4a_hmac_and_onboarding.py`
- `test_phase3_n8n_workflows.py`
- `test_n8n_communications.py`
- `test_phase2_outbox_and_resend.py`
- `test_recipient_resolver.py`
- `test_governance_auth_expiry.py`
- `test_i3_notifications.py`
- `test_phase1a_rls_and_migrations.py`
- `test_phase1b_rls_and_migrations.py`
- `test_postgres_comms_integration.py`

- **Ruff:** `All checks passed!` (`backend/tests/test_phase4b_staging_e2e.py`, `backend/app/features/communications`)
- **Pytest (all 11 suites against `127.0.0.1:54322`):** **`69 passed, 0 failed, 0 skipped, 1 warning`** in `8.43s` *(warning is upstream FastAPI `opentelemetry._logs` deprecation)*

## 2. Distinction Between Test Layers (Honest Classification)

| Layer | Status | Evidence |
|---|---|---|
| **Local Isolated PostgreSQL (Phase 1A/1B/2/4A/4B)** | **Verified Green** | `146/146` `FORCE RLS`, `loksuno_service_worker`, `resolve_notification_contact`, `FOR UPDATE SKIP LOCKED`, durable HMAC payload-hash conflict |
| **n8n Workflow Logic (JS executed in Node v22)** | **Verified Green** | Canonical `00`–`11` AND staging `v1HiExYynldHAHi3` / suppressors executed directly from Cloud exports |
| **FastAPI Callback & Internal APIs** | **Verified Green (TestClient)** | HMAC verifier (`200`/`200 dup`/`409`/`401`), Twilio (`401`/`200`), ElevenLabs (`401`/`200`), readiness (zero secrets) |
| **Real Hosted Cloud <-> Cloud HTTPS Canary** | **Blocked** | Requires deployed public HTTPS staging FastAPI host & separate hosted staging Supabase project |
| **Real Provider Delivery (Resend/Twilio/ElevenLabs)** | **Not Run (Intentionally Suppressed)** | Safety boundary + unverified Resend DNS + pending credential rotation |

## 3. Core Domain Event Gap (Carried Forward Honestly)

- Synthetic transaction test (`emit_domain_event_in_tx()`) passed inside a rolled-back Postgres transaction.
- **Remaining gap:** core grievance submission, assignment, reassignment, status change, escalation, field visit, and contractor write endpoints do not yet invoke `emit_domain_event_in_tx()` in production code.
