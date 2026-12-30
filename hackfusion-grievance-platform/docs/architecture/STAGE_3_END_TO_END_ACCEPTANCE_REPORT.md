# LokSuno Stage 3 — End-to-End Staging Acceptance Report

Date: `2026-12-29`
Branch: `feat/phase0-comms-reconciliation`

## Verdict: **`BLOCKED / NOT ACCEPTED` (Hosted Staging Prerequisite From Stages 1–2 Not Yet Live)**

Per Stage 3 acceptance rules, **local unit/DB tests do NOT constitute hosted staging acceptance.** Because no hosted staging Supabase project or public HTTPS staging FastAPI URL exists yet (see [STAGE_1_HOSTED_STAGING_REPORT.md](STAGE_1_HOSTED_STAGING_REPORT.md) and [STAGE_2_N8N_INTEGRATION_REPORT.md](STAGE_2_N8N_INTEGRATION_REPORT.md)), **live hosted HTTPS staging execution IDs do NOT exist and are NOT fabricated.**

---

## 1. Freshly Executed Local & Isolated-DB Regression Baseline

| Verification | Exact Command / Target | Exact Result |
|---|---|---|
| **Ruff Lint** | `communications/`, `grievance_intake_service.py`, `assignments/service.py`, `reassignment/service.py`, `sla_escalation/service.py`, `config.py`, Phase 3/4A/4B/remediation tests | **`All checks passed!`** |
| **Pytest (12 suites)** | `ISOLATED_TEST_DATABASE_URL=postgresql://postgres:postgres@127.0.0.1:54322/postgres` | **`74 passed, 0 failed, 0 skipped, 1 warning`** in `10.08s` *(warning: upstream FastAPI `opentelemetry._logs` deprecation)* |
| **Frontend TypeScript** | `npx tsc --noEmit` | **`TSC_EXIT=0`** |
| **Live Local Stack** | `http://127.0.0.1:8000/health`, `/api/v1/communications/readiness`, `http://127.0.0.1:5173/` | **All `200 OK`** |
| **n8n Cloud Audit (24 workflows)** | `n8n/backups/stage2/_stage2_final_audit.json` | **`12 canonical + 12 STAGING`**, `active_wfs: []`, `cross_leaks: []`, `real_provider_in_staging: []`, `compat_issues: []` |

---

## 2. Stage 3 Test Matrix (Honest Status Classification)

| Area | Test Scenarios | Local / Isolated-DB / JS Status | Hosted HTTPS Staging Status | Real Provider Status |
|---|---|---|---|---|
| **1. Event Lifecycle (10 events)** | `grievance.submitted`, `grievance.assigned`, `grievance.reassigned`, `grievance.status_changed`/`resolved`/`disputed`, `sla.escalated`, `field.delegation_created` wired via `app.emit_outbox_event_secure()` + rollback atomicity + `FOR UPDATE SKIP LOCKED` | **Passed** (`test_final_remediation.py`, `test_phase2_outbox_and_resend.py`, `test_phase4b_staging_e2e.py`) | **Blocked** (Stage 1) | N/A |
| **1b. Contractor/Work-Order direct DB events** | `contractor.assigned`, `contractor.acknowledged`, `contractor.decided`, `work_order.status_changed` | **Partial** (service/comms layer tested; hosted-only tables absent on local `147`-table DB) | **Blocked** (Stage 1 + 11 missing historical migrations) | N/A |
| **2. Citizen** | Contact verification, consent granted/revoked/missing, sensitive redaction, citizen voice-call hard block | **Passed** (`test_recipient_resolver.py`, `test_postgres_comms_integration.py`, `test_phase3_n8n_workflows.py`) | **Blocked** (Stage 1) | **Not run** (suppressed) |
| **3. Officer & Staff** | Assignment, reassignment, department/jurisdiction scope, expired role rejection, SLA escalation | **Passed** (`test_governance_auth_expiry.py`, `test_recipient_resolver.py`) | **Blocked** (Stage 1) | **Not run** (suppressed) |
| **4. Field Personnel** | Active vs expired delegation resolution (`audience: field_delegate`), routing (`11` & staging `cmxvX1Unn98NziOt`) | **Passed** (local DB + JS routing) | **Blocked** (Stage 1) | **Not run** (suppressed) |
| **5. Contractor** | Eligibility, ack state machine, `Wait Post-Call Window` → `Check State After Call` → `Still Unacknowledged?` → Escalate (`04` `yP3wkUHeHR6lwTst`) | **Passed** (unit + JS + Cloud graph verified) | **Blocked** (Stage 1) | **Not run** (suppressed) |
| **6. Security & Callbacks** | Valid/invalid/missing/stale HMAC, tampered body (`409`), dedicated `app.webhook_hmac_replays` (`FORCE RLS` + pruning), `X-HackFusion-Webhook-Secret` header chain, Twilio HMAC-SHA1 + spoofed `X-Forwarded-Host` (`401`), ElevenLabs HMAC-SHA256, `147/147` `FORCE RLS` | **Passed** (`test_final_remediation.py`, `test_phase4a_hmac_and_onboarding.py`, `test_phase1a/1b`) | **Blocked** (Stage 1) | N/A |
| **7. Provider Errors & Retries** | Mocked Resend/Twilio/ElevenLabs success/4xx/5xx/timeout/retry/permanent failure/idempotent callback | **Passed (mocked / JS)** (`test_n8n_communications.py`, `test_phase3_n8n_workflows.py`) | **Blocked** (Stage 1) | **Not run** (zero real sends) |
| **8. Reliability & Recovery** | Concurrent outbox claims, stale lease recovery, exponential backoff, wrong-owner fence, legacy `webhook_hmac_verification` exclusion | **Passed (local DB)** (`test_phase2_outbox_and_resend.py`, `test_final_remediation.py`) | **Blocked** (Stage 1) | N/A |
| **9. Privacy** | `saveDataSuccessExecution/ErrorExecution="none"`, `saveManualExecutions=false`, zero `$env.*`, zero SMTP, zero secrets/PII in exports/logs/readiness | **Passed (all 24 Cloud workflows + tests)** | **Blocked** (Stage 1) | N/A |

---

## 3. Staging Execution IDs & Correlation Evidence
- **Hosted n8n Cloud staging webhook execution IDs:** **None** (staging ingress `v1HiExYynldHAHi3` remains intentionally `active: false` until Stage 1 provisions a real HTTPS staging FastAPI backend).
- **Local verified DB/HTTP evidence:** `test_final_remediation.py` executed live HTTP wire-byte capture (`evt-real-http-1` / `corr-real-http-1` → `200 valid=True`), rolled-back `app.outbox_events` & `app.webhook_hmac_replays` verification against `127.0.0.1:54322`, and live FastAPI health/readiness/frontend checks on `:8000` / `:5173`.

## 4. Safety Confirmation & Unblocking Steps
- **Zero canonical production workflows activated** (all 12 canonical + all 12 staging = `active: false` / `not_published`).
- **Zero real emails, WhatsApp messages, or voice calls sent.**
- **Hosted production Supabase (`derkqrxjvjwyhkpbugsf`) untouched.**
- **To unblock Stage 3 acceptance:** Complete Stage 1 manual provisioning (separate `loksuno-staging` Supabase project + re-auth `gcloud` / deploy `Dockerfile.staging` behind HTTPS), swap `https://REPLACE_WITH_STAGING_PUBLIC_API_URL` in the 7 URL-bearing staging workflows, create a dedicated staging backend token credential in n8n UI, temporarily activate ONLY the staging ingress/flows, and re-run Stage 3 against live HTTPS.
