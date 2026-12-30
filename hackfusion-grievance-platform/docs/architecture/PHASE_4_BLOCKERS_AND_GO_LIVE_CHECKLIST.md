# Phase 4A — Remaining Blockers & Go-Live Checklist

Date: `2026-12-29`
**Current safe posture:** All 12 n8n Cloud workflows are **`active: false` / `not_published`**, `COMMUNICATION_ORCHESTRATOR_MODE=python`, `EMAIL_DELIVERY_MODE=disabled`, and hosted production Supabase is untouched.

## Human-Controlled Blockers (Required Before Phase 4B / Live Cutover)

- [ ] **1. Public HTTPS FastAPI host & domain:** Provision backend hosting (no config currently exists in `infrastructure/deployment/`), deploy behind TLS with `--proxy-headers`, set `PUBLIC_API_BASE_URL` & `PUBLIC_APP_BASE_URL`, and replace `https://REPLACE_WITH_PUBLIC_API_BASE_URL` in n8n workflows `00`, `02`, `03`, `04`, `05`, `06`, `10`, `11`.
- [ ] **2. Resend domain verification:** Add sending domain in Resend Dashboard, publish `SPF`, `DKIM`, and `DMARC` DNS records, confirm **Verified**, and update sender from `onboarding@resend.dev`.
- [ ] **3. Secret rotation:** Rotate any credentials previously exposed in screenshots (`N8N_access_Token`/MCP token, `RESEND_API_KEY`, `TWILIO_AUTH_TOKEN`, `ELEVENLABS_API_KEY`, `N8N_WEBHOOK_SECRET`), and confirm `LokSuno Backend API` (`QCs0ddl5yoTKsHI2`) in n8n matches rotated `COMMUNICATIONS_INTERNAL_TOKEN`. Update `LokSuno ElevenLabs` header format to `xi-api-key`.
- [ ] **4. Reconcile duplicate `.env` entries:** Confirm canonical `LLM_API_KEY` (2 distinct values, len 53) and E.164 `TWILIO_PHONE_NUMBER` (`+...`; currently 2 distinct values, len 10 and 12).
- [ ] **5. Configure `ELEVENLABS_WEBHOOK_SECRET`:** Generate in ElevenLabs webhook settings and set in `.env` + host secrets before enabling `05` callbacks.
- [ ] **6. Real department contact onboarding:** Populate real verified contacts using `department_contact_onboarding_template.csv`, pass `scripts/validate_department_onboarding.py`, and apply under audited admin approval (`is_real_contact=true`).
- [ ] **7. Core domain transaction event emission:** Wire `emit_domain_event_in_tx()` inside grievance submission, assignment, reassignment, status change, escalation, field delegation, and contractor assignment DB transactions (currently only `communications/` and `v4_runtime/store.py` write `app.outbox_events`).
- [ ] **8. Isolated staging environment:** Create a separate staging Supabase + FastAPI deployment, apply Phase 1A (`20261229000200`) and Phase 1B (`20261229000300`) migrations to staging first, and execute live cloud-to-staging smoke tests before any production cutover.
- [ ] **9. Explicit go-live authorization:** Only after items 1–8 pass should workflows be published, `EMAIL_DELIVERY_MODE` changed, or `COMMUNICATION_ORCHESTRATOR_MODE` moved `python` -> `shadow` -> `n8n`.

## Safety Confirmation

- Zero n8n workflows activated or published.
- Zero real emails, WhatsApp messages, or voice calls sent.
- Zero hosted production Supabase changes applied.
- Zero credentials printed or committed.
