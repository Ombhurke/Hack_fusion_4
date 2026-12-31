# Phase 3 — n8n Production Communication Orchestration Implementation Report

Date: `2026-12-29`
Instance: `https://grievance.app.n8n.cloud` (Personal workspace, 14-day free trial)
Branch: `feat/phase0-comms-reconciliation`

## 1. Executive Summary

All **12 modular workflows** for LokSuno Phase 3 are now built, hardened, cross-wired with **real cloud workflow IDs**, backed up prior to modification, exported 1:1 into `n8n/workflows/`, and independently re-audited via n8n Cloud MCP (`COMPAT_ISSUES=[]`, `findings=[]`, zero legacy SMTP nodes, zero `$env.*` references).

**All 12 workflows remain strictly `active: false` and `not_published`.** No real emails, WhatsApp messages, or voice calls were sent. Hosted Supabase was not modified. `COMMUNICATION_ORCHESTRATOR_MODE` remains `python`.

## 2. Status Classification (Honest Breakdown)

- **Implemented & Saved in n8n Cloud:** All 12 workflows (`00`–`11`). See [PHASE_3_WORKFLOW_INVENTORY.md](PHASE_3_WORKFLOW_INVENTORY.md).
- **Backed Up Before Changes:** Original 4 cloud workflows, version histories, and credential metadata saved in `n8n/backups/phase3/`. See [PHASE_3_N8N_BASELINE_AUDIT.md](PHASE_3_N8N_BASELINE_AUDIT.md).
- **Validated (Independent MCP Audit):** 12/12 workflows clean (`saveDataSuccessExecution: "none"`, `saveDataErrorExecution: "none"`, `saveManualExecutions: false`, `COMPAT_ISSUES=[]`).
- **Mock-Tested (Node.js v22 JS execution + Python pytest):** `58 passed, 4 skipped, 0 failed` (`test_phase3_n8n_workflows.py` executes the real JS Code nodes from the exported cloud workflows). Ruff passed cleanly (`All checks passed!`).
- **Provider-Tested (Real Resend / Twilio / ElevenLabs):** **Not executed** (deliberately suppressed by sandbox gating and safety boundary; compromised credentials from earlier screenshots must be rotated first).
- **End-to-End Tested (Live n8n Cloud <-> Public FastAPI):** **Blocked** by missing approved public HTTPS `PUBLIC_API_BASE_URL` and unverified Resend sending domain DNS.

## 3. Security & Architecture Highlights

1. **Single Canonical Public Ingress:** `HackFusion Communications Dispatcher` (`qPvOXdIZInnHtfsI`, `POST /webhook/hackfusion/communications`, `rawBody: true`) strips caller-supplied recipient PII and hands off to `LokSuno - Central Notification Router` (`2U55qHY1Tj05dw8Q`, refactored to `executeWorkflowTrigger`).
2. **Backend HMAC-SHA256 Limitation (Documented Honestly):** Per `n8n-skills` v`1.3.0` (`CUSTOM_CREDENTIALS.md`), n8n's `Crypto` node secret field cannot bind to an encrypted credential, and n8n Cloud free trial does not expose `$env.*` or `$vars.*`. Therefore:
   - Static `X-HackFusion-Webhook-Secret` (`KgznHmNPYz8qQfpf`) is kept **only** as defense-in-depth layer 1 — NOT treated as equivalent to HMAC-SHA256.
   - Both ingress (`00`) and router (`01`) strictly enforce `X-LokSuno-Signature: t=<unix>,v1=<64-hex>` format and 5-minute replay freshness.
   - No secret is hardcoded in any Code node. Authoritative raw-body HMAC verification requires either a protected backend-assisted verify endpoint (recommended when public HTTPS API URL is deployed) or self-hosted n8n with encrypted env/vault binding before switching `COMMUNICATION_ORCHESTRATOR_MODE` to `n8n`.
3. **Strict Privacy & Retention:** Every workflow enforces `saveDataSuccessExecution: "none"`, `saveDataErrorExecution: "none"`, `saveManualExecutions: false`, and empty `pinData`. Router strips `recipient` PII and `grievance.description` immediately. Error Handler (`06`) scrubs emails, phone numbers, Bearer tokens, `?token=` params, JWTs, and API keys (`sk_`/`xi_`/`re_`).
4. **Explicit Sandbox Gating on Every Channel:** Email (`07`), WhatsApp (`08`), and AI Voice (`09`) default to `delivery_mode: 'sandbox'` and **suppress** real provider API calls unless `delivery_mode === 'live'` AND all policy checks pass. Citizens are unconditionally blocked from automated voice calls even in `live` mode.
5. **Single Delivery Owner & Canonical Contractor Model:** Zero legacy SMTP `emailSend` nodes remain. Contractor flow (`03` + `04`) uses `field_contacts` + `contractor_assignments` + `work_orders` + `field_visit_schedules` via backend `POST /internal/communications/resolve-dispatch`, preserving `Wait Post-Call Window` -> `Check State After Call` -> `Still Unacknowledged?` before escalation.

## 4. Safe `.env` Cleanup Summary (Zero Secret Values Exposed)

- Local backup created at `.env.bak.phase3` (ignored by `.env.*` in `.gitignore`).
- Removed the accidental raw JSON block (`{ "mcpServers": ... }`, 11 lines) after confirming `C:\Users\ASUS\.gemini\config\mcp_config.json` is populated and working.
- Verified trailing accidental string was already absent; `.env` now parses cleanly (`107` lines, `0` non-env lines).
- **Preserved intentionally (decision required):**
  - `LLM_API_KEY`: appears twice with **2 distinct values** (both length 53) — NOT deleted because they are not identical.
  - `TWILIO_PHONE_NUMBER`: appears twice with **2 distinct values** (lengths 10 and 12) — NOT deleted until you confirm the provisioned E.164 Twilio sender.

## 5. Outstanding External Dependencies & Action Items (Human-Controlled)

| Item | Status | Required Action |
|---|---|---|
| **Public HTTPS API Base URL** (`PUBLIC_API_BASE_URL` / `PUBLIC_APP_BASE_URL`) | Missing | Deploy FastAPI behind HTTPS and replace `https://REPLACE_WITH_PUBLIC_API_BASE_URL` in workflows `02`, `03`, `04`, `05`, `06`, `10`, `11`. |
| **Resend Sending Domain DNS** (`SPF`/`DKIM`/`DMARC`) | Unverified | Verify your domain in Resend dashboard and replace `onboarding@resend.dev` sender once verified. |
| **Credential Rotation** | Action Required | Rotate any credentials previously visible in screenshots/logs (`N8N_access_Token` / MCP token, `RESEND_API_KEY`, `TWILIO_AUTH_TOKEN`, `ELEVENLABS_API_KEY` if exposed, and confirm `LokSuno Backend API` holds rotated `COMMUNICATIONS_INTERNAL_TOKEN`). Update them directly in n8n Credentials UI. |
| **Authoritative HMAC Verification** | Design Gap (n8n Cloud) | Add a protected backend-assisted HMAC verify endpoint (or self-hosted secret binding) before activating `00` for live traffic. |
| **`ELEVENLABS_WEBHOOK_SECRET`** | Missing locally | Configure in `.env` and ElevenLabs dashboard before activating `05` callbacks. |
| **Duplicate `.env` Keys** | Needs confirmation | Confirm which `LLM_API_KEY` and which `TWILIO_PHONE_NUMBER` (E.164 format) is canonical, then remove the obsolete line locally. |
| **Phase 1A/1B/2 Postgres Tests (`4 skipped`)** | Skipped in this run | Run with `TEST_DATABASE_URL` pointing to isolated local Supabase Postgres `127.0.0.1:54322` when confirming DB regressions prior to Phase 4. |

## 6. Strict Boundaries Confirmation

- [x] Zero workflows activated or published (`active: false`, `not_published` across all 12).
- [x] Zero real emails, WhatsApp messages, or voice calls sent.
- [x] Zero hosted Supabase schema or data changes performed.
- [x] `COMMUNICATION_ORCHESTRATOR_MODE` remains `python`.
- [x] Zero secrets printed, committed, or exported into workflow JSONs.
