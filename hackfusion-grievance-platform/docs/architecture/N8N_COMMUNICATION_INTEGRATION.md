# LokSuno — n8n Multi-Channel Communication Integration Guide

This document describes the implemented n8n communication orchestration layer, backend endpoints, credential references, environment variables, and rollback-safe rollout steps.

> **Audit Reference:** See [N8N_COMMUNICATION_AUDIT.md](./N8N_COMMUNICATION_AUDIT.md) for the Phase 1 audit of the existing Python email, Gmail OAuth, fieldwork dispatch, and milestone notice layers (all preserved intact for instant rollback).

---

## 1. Architecture Overview

```text
FastAPI Backend (Source of Truth)
  │  COMMUNICATION_ORCHESTRATOR_MODE = python (default) | shadow | n8n
  │  Signed event (X-LokSuno-Signature HMAC-SHA256)
  ▼
n8n Workflow 01: Central Notification Router (/webhook/loksuno-events)
  ├── citizen.*          ──► Workflow 02: Citizen Email Notifications (EN/HI/MR, SMTP)
  └── worker.assignment.*──► Workflow 04: Contractor Communication Orchestrator
                               ├── Ch 1: Workflow 03 (Worker Assignment Email, signed links)
                               ├── Wait WORKER_EMAIL_ACK_TIMEOUT_MINUTES
                               ├── GET /internal/assignments/{id}/communication-state
                               ├── Ch 2: Twilio WhatsApp (only if opt-in + Asia/Kolkata hours)
                               ├── Wait WORKER_WHATSAPP_ACK_TIMEOUT_MINUTES
                               ├── GET /internal/assignments/{id}/communication-state
                               ├── Ch 3: ElevenLabs + Twilio AI Voice Call (explicit confirmation only)
                               └── POST /internal/communications/escalation (if still unacknowledged)

Inbound Callbacks ──► Workflow 05: Inbound Communication Handler
  └── Forwards raw headers/signatures verbatim to FastAPI /api/v1/communications/*

Workflow Errors ───► Workflow 06: Communication Error Handler
  └── Classifies RETRYABLE/PERMANENT, scrubs PII, escalates to backend + alerts officer email
```

---

## 2. Backend Files Added / Extended

| File | Purpose |
|---|---|
| `backend/app/features/communications/schemas.py` | Strict Pydantic v2 contracts (`CommunicationEventPayload`, `WorkerAckStateResponse`, `RecordWorkerAckRequest`, `DeliveryStatusWebhookRequest`, `EscalationRequest`, `ElevenLabsCallOutcomeRequest`) |
| `backend/app/features/communications/security.py` | HMAC-SHA256 action tokens, internal Bearer token check, outbound n8n webhook signing, Twilio `X-Twilio-Signature` (HMAC-SHA1), ElevenLabs `ElevenLabs-Signature` (`t=...,v0=...`), E.164 normalization, `Asia/Kolkata` contact hours |
| `backend/app/features/communications/n8n_client.py` | Signed `N8nWebhookClient`, repository port, thread-safe `InMemoryCommunicationRepository` |
| `backend/app/features/communications/service.py` | `CommunicationOrchestrationService` — authoritative state machine separating `delivery_status` from `acknowledgement_status`, citizen guards, voice explicit-confirmation gate, idempotency |
| `backend/app/features/communications/router.py` | `/internal/*` (also mounted at `/api/v1/internal/*`) and `/api/v1/communications/*` endpoints |
| `backend/app/features/notifications/service.py` | Added `N8nNotificationTransport` alongside untouched `SmtpNotificationTransport` |
| `backend/app/core/config.py` | Added n8n, communications, Twilio, and ElevenLabs settings |
| `backend/app/features/communications/recipient_resolver.py` | Production DB-backed resolver for citizens, officers/staff, field delegates & contractors (`app.resolve_notification_contact`, `staff_assignments`, `field_delegations`, `contractor_assignments`, `field_contacts`) |
| `backend/app/features/communications/postgres_repository.py` | Durable repository mapped to live `app.outbox_events`, `app.contractor_assignments` & `app.contractor_communication_logs` (zero duplicate tables) |
| `backend/app/features/communications/outbox_publisher.py` | Transactional `app.outbox_events` emitter (`emit_domain_event_in_tx`) & lease-fenced F10-06 publisher (`_lease_owner`, `_lease_until`, `_next_retry_at`, `_publish_attempts` in `safe_payload`) invoked from `workflow_worker.py` (emits PII-free HMAC-signed triggers only) |
| `backend/app/features/notifications/service.py` | Preserves `SmtpNotificationTransport` (rollback) and `N8nNotificationTransport` (delegates to n8n). No competing Python Resend sender — Resend is wired exclusively in Phase 3 n8n Email Delivery workflow to prevent split-brain retries. |
| `supabase/migrations/20261229000200_production_comms_rls_and_outbox_hardening.sql` | **Unapplied Phase 1A** (non-colliding; live ends at `20261229000100`): FORCE RLS on mailbox secrets, `outbox_events`/`consent_records` worker policies, `app.resolve_notification_contact(uuid)` RPC, minimal call-audit columns on `contractor_assignments` |
| `supabase/migrations/20261229000300_force_rls_live_tables_hardening.sql` | **Unapplied Phase 1B**: isolated `FORCE ROW LEVEL SECURITY` hardening on the 28 live tables missing FORCE RLS (rehearse separately in Docker/staging clone) |

---

## 3. Workflow JSON Backups (`n8n/workflows/`)

All backups are committed with `"active": false` and contain **zero credentials or secrets**.

1. `01_central_notification_router.json` — `LokSuno - Central Notification Router`
2. `02_citizen_email_notifications.json` — `LokSuno - Citizen Email Notifications`
3. `03_worker_assignment_email.json` — `LokSuno - Worker Assignment Email`
4. `04_contractor_communication_orchestrator.json` — `LokSuno - Contractor Communication Orchestrator`
5. `05_inbound_communication_handler.json` — `LokSuno - Inbound Communication Handler`
6. `06_communication_error_handler.json` — `LokSuno - Communication Error Handler`

### Approved Email Architecture (Single Delivery Owner Per Channel)
- **Backend ownership:** Recipient resolution, consent (`NOTIFICATION_UPDATES`), eligibility, authorization, `email_delivery_policy.py` sandbox gating, and domain-event tracking (`app.outbox_events`).
- **n8n ownership:** Orchestration and channel delivery (no competing Python Resend sender!).
- **Preferred transactional relay (Phase 3 n8n Email Delivery workflow):** **Resend** (`smtp.resend.com` or Resend HTTP API). **Status: Domain NOT YET VERIFIED** — before live delivery, complete Resend DNS verification:
  1. Add and verify your sending domain in Resend Dashboard (status must show `Verified`).
  2. Configure DNS **SPF**, **DKIM**, and **DMARC** records required by Resend.
  3. Set `RESEND_FROM_EMAIL` to an address on that verified domain (never `.local` or `.example`).
  4. Keep `EMAIL_DELIVERY_MODE=sandbox` with `EMAIL_SANDBOX_ALLOWLIST` until verified in staging; switch to `live` only for production cutover.
- **Department-specific mailbox operations:** Preserve existing **Gmail OAuth** integration (`GMAIL_OAUTH_*` + `department_ai/gmail_client.py` + `app.department_mailbox_connections`).

### n8n Cloud Configuration Note
n8n Cloud does **not** expose arbitrary OS environment variables (`$env.*`) on starter/cloud workspaces. Store secrets and endpoints in **n8n encrypted Credentials** and **n8n Variables / Config nodes** (`LOKSUNO_API_BASE_URL`, sub-workflow IDs, `TWILIO_WHATSAPP_FROM`, `ELEVENLABS_AGENT_ID`, `ELEVENLABS_AGENT_PHONE_NUMBER_ID`) rather than assuming OS env vars.

### Required n8n Encrypted Credentials (create manually in n8n UI)

| Credential Name | Type | Secret Field(s) |
|---|---|---|
| `LokSuno Email SMTP` | SMTP | Host, Port, Username, Password |
| `LokSuno Twilio` | Twilio API | Account SID, Auth Token |
| `LokSuno ElevenLabs` | Header Auth | Header `xi-api-key` = ElevenLabs API Key |
| `LokSuno Backend API` | Header Auth | Header `Authorization` = `Bearer <COMMUNICATIONS_INTERNAL_TOKEN>` |

### Required n8n Environment Variables

- `LOKSUNO_API_BASE_URL` (HTTPS backend base URL reachable by n8n Cloud)
- `N8N_WF02_CITIZEN_EMAIL_ID`, `N8N_WF03_WORKER_EMAIL_ID`, `N8N_WF04_CONTRACTOR_ORCHESTRATOR_ID` (populated after import/sync)
- `N8N_REQUIRE_WEBHOOK_SIGNATURE=true`
- `WORKER_EMAIL_ACK_TIMEOUT_MINUTES=30`, `WORKER_WHATSAPP_ACK_TIMEOUT_MINUTES=30`
- `TWILIO_WHATSAPP_FROM` (e.g. `whatsapp:+14155238886` sandbox or approved WhatsApp Business sender)
- `ELEVENLABS_AGENT_ID`, `ELEVENLABS_AGENT_PHONE_NUMBER_ID`
- `SMTP_FROM_EMAIL`, `OFFICER_ALERT_EMAIL`

---

## 4. Pushing Workflows to n8n Cloud

1. **MCP Path:** Replace `REPLACE_WITH_NEW_TOKEN_LOCALLY` in `~/.gemini/config/mcp_config.json` with a fresh n8n MCP token (never commit or paste tokens into chat). Reload MCP Manager in Antigravity.
2. **REST API Path:** Generate an API key in n8n Cloud → **Settings** → **n8n API**, add `N8N_API_KEY` to your local `.env`, and run:

```powershell
backend\.venv\Scripts\python.exe scripts\sync_n8n_workflows.py
```

Workflows are created/updated **inactive** (`active: false`). Test with sandbox recipients before activating.

---

## 5. Rollback-Safe Cutover Steps

1. Keep `COMMUNICATION_ORCHESTRATOR_MODE=python` (default) during initial setup and apply migration `20261228000100_n8n_communication_orchestration.sql` to an isolated DB first.
2. Switch to `COMMUNICATION_ORCHESTRATOR_MODE=shadow` to mirror events to n8n while Python continues owning delivery.
3. Verify `GET /api/v1/communications/readiness` reports all required boolean flags `true` and execute end-to-end sandbox tests across email, WhatsApp, and ElevenLabs voice call.
4. Switch to `COMMUNICATION_ORCHESTRATOR_MODE=n8n` only after verification. To roll back immediately with zero data loss, change the flag back to `python`.

---

## 6. Verification Status & Pending Manual Items

### Locally Verified (2026-12-29 — Isolated Local Supabase Postgres 17.12 on `D:\Docker\wsl\disk`)
- **Phase 1A (`20261229000200_production_comms_rls_and_outbox_hardening.sql`):** Applied twice (idempotent), verified mailbox secret `ENABLE` + `FORCE RLS`, `outbox_events` / `consent_records` worker grants & policies, `staff_assignments_role_check` Option A (`officer`, `supervisor`, `admin`), and `app.resolve_notification_contact(uuid)` RPC enforcement (`backend/tests/test_phase1a_rls_and_migrations.py`).
- **Phase 1B (`20261229000300_force_rls_live_tables_hardening.sql`):** Rehearsed across all **28/28** target tables (18 repo-migrated + 10 rollback-only catalog baseline fixtures inside a single rolled-back transaction), passing the full 6-point matrix: `anon` denied on all 28 tables, citizen A vs B isolation, officer dept X vs Y isolation, worker with vs without `app.execution_context='backend_worker'`, and immutability/eligibility triggers (`trg_c9_dispute_immutable`, `trg_grievance_message_immutable`, `trg_validate_c9_feedback_eligibility`) under `FORCE ROW LEVEL SECURITY` (`backend/tests/test_phase1b_rls_and_migrations.py`).
- **Phase 2 (Durable Repository Wiring & Live Check Fixes):** Fixed live `app.contractor_communication_logs` CHECK-constraint mismatches (`'CONTRACTOR'`, uppercase `EMAIL`/`WHATSAPP`/`PHONE_CALL`/`IN_APP`, `READ` -> `DELIVERED`), Phase 1A extension column round-trip + `work_order_id` hydration in `get_worker_state()`, normalized phone matching in `find_latest_assignment_for_phone()`, and environment-safe default wiring (`PostgresCommunicationRepository` + `PostgresRecipientResolver` auto-selected when `DATABASE_URL` is set and `APP_ENV != 'test'`). Verified end-to-end against isolated local Postgres 17.12 (`backend/tests/test_postgres_comms_integration.py`).
- **Phase 3 (n8n Pull-Based Workflow Hardening):** Updated `02_citizen_email_notifications.json` and `03_worker_assignment_email.json` to call `POST /internal/communications/resolve-dispatch` and gate on `allowed === true`; updated `04_contractor_communication_orchestrator.json` to re-resolve live before WhatsApp and Voice Call and added `Check State After Call` before `Still Unacknowledged?`; switched `05_inbound_communication_handler.json` to preserve raw webhook bodies for HMAC/signature forwarding; expanded PII/secret scrubbing in `06_communication_error_handler.json` (JWT/API key/query token).

### Pending Live/Staging Items (Not Applied Without Explicit Approval & Credentials)
- **Hosted Supabase (`derkqrxjvjwyhkpbugsf`):** Neither Phase 1A (`20261229000200`) nor Phase 1B (`20261229000300`) has been applied to hosted Supabase. Take/confirm backup/PITR and obtain explicit release approval first. Also note: 10 of the Phase 1B tables + 4 `app.field_contacts` columns exist on live Supabase only (documented in `supabase/baselines/20261229_live_only_catalog_baseline.txt`).
- **n8n Cloud Sync:** `N8N_API_KEY` / fresh n8n MCP Bearer token (`~/.gemini/config/mcp_config.json`) required before running `scripts/sync_n8n_workflows.py` (workflows remain `"active": false`). Also inspect `HackFusion Communications Dispatcher` (`qPvOXdIZInnHtfsl`) before live cutover.
- **Twilio / ElevenLabs / Resend Live Cutover:** `TWILIO_WHATSAPP_FROM`, `TWILIO_PHONE_NUMBER`, WhatsApp template approval, `ELEVENLABS_AGENT_ID`, `ELEVENLABS_AGENT_PHONE_NUMBER_ID`, `ELEVENLABS_WEBHOOK_SECRET`, and note that Twilio's `X-Twilio-Signature` verifies the exact public URL received by Twilio (when forwarding via n8n Cloud, verify signature against the public URL or terminate Twilio webhooks directly on FastAPI HTTPS).
- **Secrets to configure locally before switching `COMMUNICATION_ORCHESTRATOR_MODE=n8n`:** `COMMUNICATIONS_INTERNAL_TOKEN`, `COMMUNICATIONS_ACTION_TOKEN_SECRET`, `N8N_WEBHOOK_URL`, `N8N_WEBHOOK_SECRET`.
