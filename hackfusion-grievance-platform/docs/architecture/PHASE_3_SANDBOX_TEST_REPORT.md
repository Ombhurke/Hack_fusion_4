# Phase 3 — Sandbox & Regression Test Report

Executed: `2026-12-29` (offline / mocked / Node.js `v22.18.0` execution of real workflow JS Code nodes — zero real emails, WhatsApp messages, voice calls, or hosted Supabase queries).

## 1. Automated Test Execution Summary

| Check / Suite | Command | Result | Notes |
|---|---|---|---|
| **Ruff (backend comms)** | `backend\.venv\Scripts\ruff.exe check backend/app/features/communications backend/app/jobs/workflow_worker.py backend/app/core/config.py backend/app/features/notifications/service.py` | **Passed** (`All checks passed!`) | Zero lint errors |
| **Pytest (Phase 1–3 suites)** | `backend\.venv\Scripts\pytest.exe -q backend/tests/test_phase3_n8n_workflows.py backend/tests/test_n8n_communications.py backend/tests/test_phase2_outbox_and_resend.py backend/tests/test_recipient_resolver.py backend/tests/test_governance_auth_expiry.py backend/tests/test_i3_notifications.py backend/tests/test_phase1a_rls_and_migrations.py backend/tests/test_phase1b_rls_and_migrations.py backend/tests/test_postgres_comms_integration.py` | **`58 passed, 4 skipped, 1 warning`** in `10.09s` | 0 failed; 1 upstream FastAPI `opentelemetry._logs` deprecation warning; 4 skipped require live `TEST_DATABASE_URL` |
| **Independent MCP audit** | `inspect_and_sync_phase3.py` | **`12/12 clean, COMPAT_ISSUES=[]`** | `active=false`, `pub=not_published`, `ok=none/err=none`, `findings=[]`, `smtp=False` |

## 2. Sandbox Coverage Matrix (`backend/tests/test_phase3_n8n_workflows.py`)

Distinguishing clearly between **mock-tested**, **validated**, **provider-tested**, and **end-to-end tested**:

| Category | Scenario | Verified Status | Evidence |
|---|---|---|---|
| **Event ingress (`00`)** | Missing `X-LokSuno-Signature` -> `401` | **Mock-tested (JS executed)** | `test_dispatcher_ingress_validation_and_pii_stripping` |
| **Event ingress (`00`)** | Malformed signature -> `401` | **Mock-tested (JS executed)** | `test_dispatcher_ingress_validation_and_pii_stripping` |
| **Event ingress (`00`)** | Stale timestamp (>300s replay) -> `401` | **Mock-tested (JS executed)** | `test_dispatcher_ingress_validation_and_pii_stripping` |
| **Event ingress (`00`)** | Missing required schema fields -> `422` | **Mock-tested (JS executed)** | `test_dispatcher_ingress_validation_and_pii_stripping` |
| **Event ingress (`00`)** | Caller-supplied recipient PII stripped | **Mock-tested (JS executed)** | `recipient` and `grievance.description` stripped |
| **Event ingress (`00`)** | Cryptographic HMAC-SHA256 verification vs raw bytes | **Blocked (n8n Cloud limitation)** | Format/replay check enforced; authoritative raw-body HMAC verification requires backend-assisted verifier / self-hosted crypto secret binding (see Implementation Report) |
| **Router (`01`)** | Citizen + voice event forbidden -> `422` | **Mock-tested (JS executed)** | `test_router_routes_dedupes_and_blocks_cross_audience_voice` |
| **Router (`01`)** | Duplicate `event_id` ignored | **Mock-tested (JS executed)** | `$getWorkflowStaticData` dedupe test passed |
| **Router (`01`)** | Routes to Citizen / Contractor / Officer / Field / Unsupported | **Mock-tested (JS executed)** | All 5 routes verified |
| **Email (`07` Resend)** | Invalid recipient -> `skipped` | **Mock-tested (JS executed)** | `test_resend_email_sandbox_allowlist_and_live_gate` |
| **Email (`07` Resend)** | `delivery_mode='sandbox'` -> `sandbox_suppressed` | **Mock-tested (JS executed)** | Prevents real API call even if allowlist is empty |
| **Email (`07` Resend)** | Sandbox allowlist blocks non-listed email | **Mock-tested (JS executed)** | `blocked_sandbox` |
| **Email (`07` Resend)** | Live mode payload structure | **Mock-tested (JS executed)** | `resend_payload.to == ['ok@example.com']` |
| **Email (`07` Resend)** | Real Resend delivery / DNS verification | **Not run (Blocked by domain DNS + safety boundary)** | `RESEND_FROM_EMAIL` domain SPF/DKIM/DMARC not yet verified |
| **WhatsApp (`08`)** | Backend denied -> `blocked_policy` | **Mock-tested (JS executed)** | `test_whatsapp_policy_and_sandbox_gate` |
| **WhatsApp (`08`)** | Explicit opt-out -> `whatsapp_opt_out` | **Mock-tested (JS executed)** | Blocked |
| **WhatsApp (`08`)** | Invalid E.164 phone -> `skipped` | **Mock-tested (JS executed)** | Blocked |
| **WhatsApp (`08`)** | Sandbox mode -> `sandbox_suppressed` | **Mock-tested (JS executed)** | Real Twilio call unreachable |
| **WhatsApp (`08`)** | Real Twilio delivery / callback | **Not run (safety boundary)** | No real messages sent |
| **Voice (`09`)** | Citizen voice call -> `blocked_citizen_voice_forbidden` | **Mock-tested (JS executed)** | Hard-blocked even in `live` mode |
| **Voice (`09`)** | Backend denied / outside calling window -> `blocked_policy` | **Mock-tested (JS executed)** | `test_voice_blocks_citizens_window_and_sandbox` |
| **Voice (`09`)** | Sandbox mode -> `sandbox_suppressed` | **Mock-tested (JS executed)** | Real ElevenLabs call unreachable |
| **Voice (`09`)** | Real ElevenLabs/Twilio outbound call | **Not run (safety boundary)** | No real calls placed |
| **Error Handler (`06`)** | Scrubs email, phone, Bearer token, `?token=`, API keys | **Mock-tested (JS executed)** | `test_error_handler_scrubs_pii_and_classifies_errors` |
| **Error Handler (`06`)** | Classifies `RETRYABLE` vs `PERMANENT` | **Mock-tested (JS executed)** | `503 timeout` -> `RETRYABLE`; `401 invalid signature` -> `PERMANENT` |
| **Privacy & Hygiene (all 12)** | `active=false`, `ok=none`, `err=none`, `manual=false`, zero `$env.`, zero SMTP, zero placeholders, zero localhost, zero secrets | **Validated (all 12 exported JSONs)** | `test_workflow_is_inactive_private_and_secret_free` (12/12 passed) |
| **Backend Resolution** | Citizen, consent granted/revoked/missing, officer expiry, field delegation, contractor | **Mock-tested (Python unit tests)** | `test_recipient_resolver.py`, `test_governance_auth_expiry.py`, `test_phase2_outbox_and_resend.py` (included in 58 passed) |
| **End-to-End Cloud -> Backend** | Live n8n Cloud -> FastAPI `resolve-dispatch` | **Blocked by external dependency** | Missing approved public HTTPS `PUBLIC_API_BASE_URL` |

## 3. Defects Found & Fixed During Verification

1. **`2U55qHY1Tj05dw8Q` Trigger Incompatibility:** `HackFusion Communications Dispatcher` called `2U55qHY1Tj05dw8Q` via `executeWorkflow`, but the child still had a `webhook` trigger. Fixed in n8n Cloud by refactoring `2U55qHY1Tj05dw8Q` to `executeWorkflowTrigger` and JSON return nodes; re-audit confirmed `COMPAT_ISSUES=[]`.
2. **`04` Missing Post-Call State Gate:** Initial refactored `yP3wkUHeHR6lwTst` escalated immediately after initiating an AI call and used node name `Resolve Voice Dispatch`. Fixed in n8n Cloud by renaming to `Resolve Voice Call Dispatch` and inserting `Wait Post-Call Window` (10 min) -> `Check State After Call` -> `Still Unacknowledged?` before escalating.
3. **Strict `DeliveryStatusWebhookRequest` (`extra="forbid"`) Mismatch:** Prior drafts sent `'SKIPPED'` / `'EMAIL_SKIPPED'`, which would trigger FastAPI `422`. Fixed in `02` (`T3mkfJjCxfAsRztG`) and `03` (`n0ZAOhJREo2ZKOa8`) with `Was Email Sent Or Failed?` guard emitting only `'SENT'` or `'FAILED'`.
4. **WhatsApp Gate Schema Alignment (`08`):** `ResolveDispatchResponse` does not include a separate `whatsapp_opt_in` field (backend `allowed: true` for `channel: 'whatsapp'` is authoritative). Fixed `dAZCcC4FkHL4fjeF` to trust backend `allowed === true && channel === 'whatsapp'` while still blocking explicit `whatsapp_opt_in === false`.
