# Phase 5 — Production Deployment Plan & Staged Cutover

Date: `2026-12-29`
Current mode: **`COMMUNICATION_ORCHESTRATOR_MODE=python`** (`EMAIL_DELIVERY_MODE=disabled`).

## 1. Prerequisites Before Any Production Deployment

1. Provision production HTTPS FastAPI host (e.g., Cloud Run with `--proxy-headers --forwarded-allow-ips=*` so `X-Twilio-Signature` validates `https://` URLs) and frontend HTTPS host.
2. Verify Resend domain (`SPF`, `DKIM`, `DMARC`), Twilio WhatsApp sender & E.164 voice number, and ElevenLabs outbound phone + `ELEVENLABS_WEBHOOK_SECRET`.
3. Rotate all screenshot-exposed credentials and update n8n Credentials UI (`LokSuno Backend API`, `LokSuno Resend API`, `LokSuno Twilio`, `LokSuno ElevenLabs` with `xi-api-key`).
4. Replace `https://REPLACE_WITH_PUBLIC_API_BASE_URL` in canonical workflows `00`, `02`, `03`, `04`, `05`, `06`, `10`, `11` and re-run `inspect_and_sync_phase3.py` + `test_phase3_n8n_workflows.py`.
5. Wire `emit_domain_event_in_tx()` inside all core grievance, assignment, reassignment, status-change, escalation, field delegation, and contractor write transactions.
6. Complete hosted staging rehearsal first (`Dockerfile.staging` + separate staging Supabase project).
7. Onboard verified real department contacts (`is_real_contact=true`).

## 2. Single Authoritative Delivery Ownership

- **Backend (FastAPI + PostgreSQL):** Recipient resolution, consent, eligibility, authorization, HMAC verification, durable event/delivery audit state.
- **Email:** n8n (`07` `Xue8jSqXcMZhxleY`) + Resend (zero SMTP fallback).
- **WhatsApp:** n8n (`08` `dAZCcC4FkHL4fjeF`) + Twilio.
- **Approved Voice (never citizens):** n8n (`09` `NtKJKYk8BwwpcFmr`) + ElevenLabs/Twilio.

## 3. Staged Rollout Strategy (`python` -> `shadow` -> Canary -> Expansion -> Full)

| Stage | Config | Delivery Owner | Exit Gate / Acceptance Threshold |
|---|---|---|---|
| **A — Python** *(Current)* | `MODE=python`, workflows `active=false` | Existing Python path | Baseline error rate & outbox health confirmed |
| **B — Shadow** | `MODE=shadow`, `00`–`11` active in **sandbox/suppress** mode | Python sends; n8n logs routing only | 0% cross-audience violations, 0 HMAC errors, 0 duplicate deliveries, 100% consent match vs Python over 48h |
| **C — Controlled Canary** | Approved single department + allowlisted real team recipients, `delivery_mode='live'` on allowlist only | n8n owns canary scope; Python excluded from canary events | >=99% delivery success, 0 duplicates, 0 unauthorized sends, 100% callback signature verification over 24–72h |
| **D — Gradual Expansion** | Expand department-by-department (25% -> 50% -> 100%) | n8n | Error rate <1%, retry rate <5%, outbox p95 publish lag <60s, 0 privacy leaks |
| **E — Full Production** | Explicit user approval required | n8n | Python rollback path preserved (`MODE=python`) |
