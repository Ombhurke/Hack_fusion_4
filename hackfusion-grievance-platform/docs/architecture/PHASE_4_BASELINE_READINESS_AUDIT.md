# Phase 4A — Baseline Readiness Audit (Independent Verification)

Date: `2026-12-29`
Branch: `feat/phase0-comms-reconciliation`

## 1. Verified Completed Foundations

| Component | Verified State | Evidence |
|---|---|---|
| Phase 0–1B schema/RLS migrations (local only) | Ready in repo, unapplied to hosted Supabase | `20261229000200_production_comms_rls_and_outbox_hardening.sql`, `20261229000300_force_rls_live_tables_hardening.sql` |
| Transactional outbox publisher (`app.outbox_events`) | Implemented (`FOR UPDATE SKIP LOCKED`, lease fencing, exponential backoff) | `backend/app/features/communications/outbox_publisher.py`, `backend/app/jobs/workflow_worker.py` |
| Recipient resolver & consent enforcement | Implemented fail-closed against live Postgres schema | `backend/app/features/communications/recipient_resolver.py`, `backend/app/features/governance_auth.py` |
| n8n Cloud workflows (`00`–`11`) | All 12 saved in Cloud, synced 1:1 in `n8n/workflows/`, `active: false`, `not_published`, `COMPAT_ISSUES=[]`, `saveDataSuccessExecution/ErrorExecution="none"`, zero `$env.*`, zero SMTP | Verified via independent MCP audit (`n8n/backups/phase3/_final_audit.json`) |
| Single email delivery owner | Resend (`Xue8jSqXcMZhxleY`); legacy SMTP superseded; competing Python Resend sender removed | `backend/app/features/notifications/service.py` |
| Local `.env` raw MCP JSON cleanup | Removed (backup at `.env.bak.phase3`); MCP remains in `~/.gemini/config/mcp_config.json` | Verified `107` lines, `0` non-env lines |

## 2. Real Gaps & Security Risks Identified During Independent Audit

| # | Area | Finding | Risk / Impact | Action Taken / Status |
|---|---|---|---|---|
| 1 | **Authoritative HMAC verification** | n8n Cloud cannot bind encrypted credentials to the `Crypto` node's secret field; ingress `00` previously checked format + timestamp freshness only | High | **Fixed in Phase 4A** — added protected `POST /internal/communications/verify-webhook` with constant-time HMAC-SHA256 verification and durable `app.outbox_events` payload-hash idempotency (`409` on tampered replay); wired into `qPvOXdIZInnHtfsI`. Live test still blocked by missing public HTTPS URL. |
| 2 | **Domain event emission from core transactions** | `emit_domain_event_in_tx()` in `outbox_publisher.py` is NOT yet called by core grievance submission, assignment, reassignment, status change, escalation, field visit, or contractor write transactions (only `communications/` and `v4_runtime/store.py` reference `outbox_events`). | High | **Documented gap** — must be wired inside each owning business transaction before enabling `COMMUNICATION_ORCHESTRATOR_MODE=n8n`. |
| 3 | **Public HTTPS FastAPI deployment** | `infrastructure/deployment/` contains only `.gitkeep`. No backend hosting platform or public HTTPS API hostname exists in the repo. Workflows `02`, `03`, `04`, `05`, `06`, `10`, `11` still use `https://REPLACE_WITH_PUBLIC_API_BASE_URL`. | High (Blocker) | **Blocked on hosting/domain decision** — no fabricated URLs substituted. |
| 4 | **Twilio webhook reverse-proxy URL** | `twilio_inbound_whatsapp` & `twilio_delivery_status_callback` verify `X-Twilio-Signature` over `str(request.url)`. Behind TLS-terminating proxies, `request.url` can show `http://` instead of `https://` unless Uvicorn runs with `--proxy-headers` and `forwarded-allow-ips`. | Medium | Documented in Go-Live Checklist. |
| 5 | **Resend sending domain DNS** | `RESEND_FROM_EMAIL` domain SPF/DKIM/DMARC verification is unconfirmed; `07_resend_email_delivery.json` keeps `onboarding@resend.dev` and `delivery_mode: 'sandbox'`. | High (Blocker) | Requires user DNS verification in Resend dashboard. |
| 6 | **Demo department contacts** | Earlier hosted audit reported 20 departments with `is_real_contact=false`. Local isolated DB has `0` rows in `app.departments`. | High (Blocker) | Created CSV onboarding template + read-only validator (`scripts/validate_department_onboarding.py`). No invented contacts inserted. |
| 7 | **Potentially compromised credentials** | Earlier screenshots exposed token/key fields; `.env` also has 2 distinct `LLM_API_KEY` values and 2 distinct `TWILIO_PHONE_NUMBER` values. | High | Listed by name only for user rotation and reconciliation. |
| 8 | **Staging environment** | No separate staging Supabase or staging FastAPI deployment configuration exists in the repository. | Medium | Documented isolated staging rollout plan; hosted production is NOT treated as staging. |
