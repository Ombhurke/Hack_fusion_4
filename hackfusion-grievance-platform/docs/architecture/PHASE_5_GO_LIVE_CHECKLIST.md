# Phase 5 — Explicit GO-LIVE Approval Gate & Checklist

Date: `2026-12-29`
**Status: `HOLD — WAITING FOR EXPLICIT USER GO-LIVE AUTHORIZATION`**

No production database migration, deployment, workflow activation, mode change, or real notification has occurred.

## Exact Scope Pending Approval (Do Not Execute Without Explicit Sign-Off)

### 1. Exact Database Migrations
- `20261229000200_production_comms_rls_and_outbox_hardening.sql`
- `20261229000300_force_rls_live_tables_hardening.sql`
*(Prerequisite: verified PITR/pg_dump backup + hosted staging rehearsal.)*

### 2. Exact Environment Variable Changes (Names Only)
- `APP_ENV=production`
- `PUBLIC_API_BASE_URL=<APPROVED_HTTPS_API_URL>`
- `PUBLIC_APP_BASE_URL=<APPROVED_HTTPS_APP_URL>`
- `CORS_ORIGINS=<APPROVED_HTTPS_APP_URL>`
- `EMAIL_DELIVERY_MODE=live` *(only after Resend domain is Verified)*
- `RESEND_FROM_EMAIL=<VERIFIED_DOMAIN_SENDER>`
- `ELEVENLABS_WEBHOOK_SECRET=<ROTATED_SECRET>`
- Canonical E.164 `TWILIO_PHONE_NUMBER` & single active `LLM_API_KEY`
- `COMMUNICATION_ORCHESTRATOR_MODE`: `python` -> `shadow` -> canary -> `n8n` (stepwise approval)

### 3. Exact n8n Cloud Workflows Affected (12 Canonical — Currently `active: false` / `not_published`)
- `qPvOXdIZInnHtfsI` (`00` Dispatcher), `2U55qHY1Tj05dw8Q` (`01` Router), `T3mkfJjCxfAsRztG` (`02` Citizen), `n0ZAOhJREo2ZKOa8` (`03` Worker Email), `yP3wkUHeHR6lwTst` (`04` Contractor Orchestrator), `hY9jIBwyEsEBjM1T` (`05` Inbound Handler), `PC6tRjVuwOOkIwH8` (`06` Error Handler), `Xue8jSqXcMZhxleY` (`07` Resend), `dAZCcC4FkHL4fjeF` (`08` WhatsApp), `NtKJKYk8BwwpcFmr` (`09` AI Voice), `6p1vRiT5kr47DLo2` (`10` Officer), `D65s9hcN3Fzzcvlg` (`11` Field).
- Archive/remove 7 `STAGING - ...` workflows (`n8n/backups/phase4b/_staging_ids.json`) after hosted staging tests finish.

## Pre-Cutover Blockers That Must Be Checked `[x]` First
- [ ] Approved public HTTPS FastAPI + frontend deployed (`--proxy-headers` enabled)
- [ ] `https://REPLACE_WITH_PUBLIC_API_BASE_URL` replaced in `00, 02, 03, 04, 05, 06, 10, 11` and re-audited
- [ ] Core domain transactions wired to `emit_domain_event_in_tx()`
- [ ] Resend domain DNS (`SPF`/`DKIM`/`DMARC`) shows **Verified**
- [ ] Twilio WhatsApp sender & E.164 voice number confirmed
- [ ] `ELEVENLABS_WEBHOOK_SECRET` configured & `LokSuno ElevenLabs` header verified (`xi-api-key`)
- [ ] All screenshot-exposed credentials rotated (`N8N_access_Token`, `RESEND_API_KEY`, `TWILIO_AUTH_TOKEN`, `ELEVENLABS_API_KEY`, `N8N_WEBHOOK_SECRET`, verify `LokSuno Backend API`)
- [ ] Real department contacts verified (`is_real_contact=true`) via `validate_department_onboarding.py`
- [ ] Hosted staging rehearsal completed with zero blockers
- [ ] Hosted production DB backup verified

## Explicit Authorization Required From User
Reply with explicit confirmation of: (1) migration set (`20261229000200`, `20261229000300`), (2) approved hosting URLs, (3) credential rotation & DNS status, and (4) permitted rollout stage (`shadow` vs named canary scope).
