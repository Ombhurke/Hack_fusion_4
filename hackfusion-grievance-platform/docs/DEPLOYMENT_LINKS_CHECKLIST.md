# LokSuno — Post-Deployment Links & Webhook Checklist

This document lists **every URL, base URL, redirect URI, provider callback, n8n workflow endpoint, and dynamic portal link** that currently points to local development (`http://127.0.0.1:...`) or placeholder HTTPS values (`REPLACE_WITH_PUBLIC_API_BASE_URL`), and **must be updated after deploying the FastAPI backend and React/Vite frontend**.

> **Placeholders used below:**
> - `<PUBLIC_APP_URL>` = Deployed frontend HTTPS origin (e.g., `https://app.loksuno.in`, **no trailing slash**)
> - `<PUBLIC_API_URL>` = Deployed FastAPI backend HTTPS origin (e.g., `https://api.loksuno.in`, **no trailing slash**)
> - `<N8N_BASE_URL>` = `https://grievance.app.n8n.cloud`
>
> **Never commit `.env`, API keys, bearer tokens, or webhook secrets.** Update secrets only inside your hosting platform, provider dashboards, and n8n encrypted credentials.

---

## 1. Backend Environment Variables (`.env` / Hosting Secrets)

| Variable | Current Local Value | Post-Deployment Value | Purpose |
|---|---|---|---|
| `APP_ENV` | `development` | `production` | Enables production URL validation & blocks localhost links in generated tokens |
| `PUBLIC_APP_BASE_URL` | `http://127.0.0.1:5173` | `<PUBLIC_APP_URL>` | Canonical public frontend base URL |
| `FRONTEND_BASE_URL` | `http://127.0.0.1:5173` | `<PUBLIC_APP_URL>` | Base URL used by signed citizen `/track`, citizen `/receipt`, and contractor `/contractor/respond` links |
| `CONTRACTOR_PORTAL_BASE_URL` | `http://127.0.0.1:5173` | `<PUBLIC_APP_URL>` | Base URL fallback for contractor portal links |
| `PUBLIC_API_BASE_URL` | `http://127.0.0.1:8000` (or blank) | `<PUBLIC_API_URL>` | Canonical backend base URL used for HMAC callback verification & webhook URL reconstruction |
| `CORS_ORIGINS` | `http://localhost:5173,http://127.0.0.1:5173` | `<PUBLIC_APP_URL>` | Restricts browser cross-origin API calls to the deployed frontend |
| `GMAIL_OAUTH_REDIRECT_URI` | `http://127.0.0.1:5173/admin/ai-employees/gmail/callback` | `<PUBLIC_APP_URL>/admin/ai-employees/gmail/callback` | Google OAuth2 callback for Gmail mailbox connection |
| `N8N_BASE_URL` | `https://grievance.app.n8n.cloud` | `<N8N_BASE_URL>` | n8n Cloud base URL |
| `N8N_WEBHOOK_URL` | _(unset / inactive locally)_ | `<N8N_BASE_URL>/webhook/hackfusion/communications` | Signed backend-to-n8n ingress webhook (`00`) |
| `COMMUNICATION_ORCHESTRATOR_MODE` | `python` (with local n8n bridge active in `development`) | `n8n` | Switches production outbound ownership cleanly to n8n Cloud and disables `live_local_dispatch.py` |
| `EMAIL_DELIVERY_MODE` | `live` | `live` | Keeps transactional email enabled (blocked placeholder domains & suppression list remain enforced) |
| `TWILIO_WEBHOOK_INBOUND_URL` | _(unset)_ | `<PUBLIC_API_URL>/api/v1/contractor-automation/webhooks/twilio/whatsapp/inbound` *(if Twilio WA enabled)* | Exact URL used for Twilio signature validation |
| `TWILIO_WEBHOOK_STATUS_URL` | _(unset)_ | `<PUBLIC_API_URL>/api/v1/communications/webhooks/twilio/status` *(if Twilio enabled)* | Exact Twilio delivery status callback URL |
| `TWILIO_WHATSAPP_WEBHOOK_BASE_URL` | _(unset)_ | `<PUBLIC_API_URL>` *(if Twilio WA enabled)* | Base URL for Twilio signature validation |
| `TWILIO_MEDIA_PUBLIC_BASE_URL` | _(unset)_ | `<PUBLIC_API_URL>` *(if Twilio media enabled)* | Public media proxy base URL |

---

## 2. Frontend Build Environment Variables (Vite)

| Variable | Current Local Value | Post-Deployment Value | Purpose |
|---|---|---|---|
| `VITE_API_BASE_URL` | `http://127.0.0.1:8000` | `<PUBLIC_API_URL>` | Base URL used by `/track`, `/receipt`, `/contractor/respond`, and portals |
| `VITE_SUPABASE_URL` | `https://derkqrxjvjwyhkpbugsf.supabase.co` | Same hosted Supabase URL (or production project URL) | Public Supabase client endpoint |
| `VITE_SUPABASE_PUBLISHABLE_KEY` | Publishable key | Same publishable key | Public Supabase anon/publishable key only (never secret key) |

---

## 3. Dynamic Portal Links Sent in Emails & WhatsApp

Once `FRONTEND_BASE_URL` / `PUBLIC_APP_BASE_URL` are set to `<PUBLIC_APP_URL>`, the backend automatically generates these URLs without code changes:

| Link Type | Current Local Format | Post-Deployment Format | Security / Behavior |
|---|---|---|---|
| **Citizen Live Status Tracking** | `http://127.0.0.1:5173/track?ref=<REF>&token=<HMAC_TOKEN>` | `<PUBLIC_APP_URL>/track?ref=<REF>&token=<HMAC_TOKEN>` | HMAC-SHA256 token (`purpose=citizen_track`, 30-day TTL); loads `GET /api/v1/citizen-track/<REF>?token=...` with privacy redaction |
| **Citizen Resolution & Feedback Receipt** *(RESOLVED/CLOSED only)* | `http://127.0.0.1:5173/receipt?ref=<REF>&token=<HMAC_TOKEN>` | `<PUBLIC_APP_URL>/receipt?ref=<REF>&token=<HMAC_TOKEN>` | HMAC-SHA256 token (`purpose=citizen_receipt`, 7-day TTL); opens `/receipt` for explicit YES/NO confirmation & optional rating |
| **Contractor Assignment Portal** | `http://127.0.0.1:5173/contractor/respond?assignment=<UUID>&token=<HMAC_TOKEN>` | `<PUBLIC_APP_URL>/contractor/respond?assignment=<UUID>&token=<HMAC_TOKEN>` | HMAC-SHA256 token (`purpose=contractor_portal`, 7-day TTL); supports `ACCEPT` / `REJECT` / `START_WORK` |
| **Contractor Verify Work & Upload Proof** *(sent after `ACCEPT`)* | `http://127.0.0.1:5173/contractor/respond?assignment=<UUID>&token=<HMAC_TOKEN>&step=verify#verify-work` | `<PUBLIC_APP_URL>/contractor/respond?assignment=<UUID>&token=<HMAC_TOKEN>&step=verify#verify-work` | Auto-scrolls to Step 3: BEFORE & AFTER photos with 150 m EXIF GPS verification + mandatory officer review |
| **Signed Worker Email Action** *(optional one-click)* | _(requires deployed backend)_ | `<PUBLIC_API_URL>/api/v1/communications/worker-action?token=<HMAC_TOKEN>` (or via n8n `<N8N_BASE_URL>/webhook/loksuno-worker-action?token=...`) | Updates comms state & syncs `app.contractor_assignments` |
| **Location Map Pin** *(contractor-only)* | `https://www.google.com/maps?q=<lat>,<lon>` | Same | Never included in citizen notifications |

> **Local-only behavior note:** In `APP_ENV=development` / `local`, `live_local_dispatch.py` injects `http://127.0.0.1:5173/...` URLs into citizen and contractor WhatsApp messages for local testing while leaving `n8n/workflows/02` and `04` unchanged. In `APP_ENV=production` or `staging`, `issue_citizen_track_link`, `issue_citizen_receipt_link`, and `issue_contractor_portal_link` return `None` if configured with `127.0.0.1` / `localhost` / `0.0.0.0`, and `n8n/workflows/02` and `04` only allow non-local `https://` URLs.

---

## 4. n8n Cloud Workflow URLs to Replace (`REPLACE_WITH_PUBLIC_API_BASE_URL` → `<PUBLIC_API_URL>`)

Replace `https://REPLACE_WITH_PUBLIC_API_BASE_URL` with `<PUBLIC_API_URL>` in all **8** workflows below, sync JSON backups under `n8n/workflows/`, verify credentials, and only then activate eligible workflows.

### `00_hackfusion_communications_dispatcher.json` — ID: `qPvOXdIZInnHtfsI`
- **Node:** `Verify HMAC With Backend` → `<PUBLIC_API_URL>/internal/communications/verify-webhook`

### `02_citizen_email_notifications.json` — ID: `T3mkfJjCxfAsRztG`
- **Node:** `Resolve Citizen Recipient From Backend` → `<PUBLIC_API_URL>/internal/communications/resolve-dispatch`
- **Node:** `Report Delivery Status To Backend` → `<PUBLIC_API_URL>/internal/communications/delivery-status`
- **Node:** `Resolve Citizen WhatsApp` → `<PUBLIC_API_URL>/internal/communications/resolve-dispatch`

### `03_worker_assignment_email.json` — ID: `n0ZAOhJREo2ZKOa8`
- **Node:** `Resolve Contractor Recipient From Backend` → `<PUBLIC_API_URL>/internal/communications/resolve-dispatch`
- **Node:** `Record EMAIL_SENT Status` → `<PUBLIC_API_URL>/internal/communications/delivery-status`

### `04_contractor_communication_orchestrator.json` — ID: `yP3wkUHeHR6lwTst`
- **Node:** `Resolve WhatsApp Dispatch` → `<PUBLIC_API_URL>/internal/communications/resolve-dispatch`
- **Node:** `Resolve Voice Call Dispatch` → `<PUBLIC_API_URL>/internal/communications/resolve-dispatch` *(keep voice disabled until approved)*
- **Node:** `Escalate Unanswered Assignment` → `<PUBLIC_API_URL>/internal/communications/escalation`
- **Node:** `Check State After Call` → `<PUBLIC_API_URL>/internal/assignments/<id>/communication-state` *(voice disabled)*
- **Node:** `Check State After 2 Hours` → `<PUBLIC_API_URL>/internal/assignments/<id>/communication-state`

### `05_inbound_communication_handler.json` — ID: `hY9jIBwyEsEBjM1T`
- **Node:** `Forward Signed Action To Backend` → `<PUBLIC_API_URL>/api/v1/communications/worker-action?token=...`
- **Node:** `Forward Meta Verify To Backend` → `<PUBLIC_API_URL>/api/v1/whatsapp/webhooks/meta?hub.mode=...&hub.verify_token=...&hub.challenge=...`
- **Node:** `Forward Meta WA With Signature` → `<PUBLIC_API_URL>/api/v1/whatsapp/webhooks/meta`
- **Node:** `Forward Twilio WA With Signature` → `<PUBLIC_API_URL>/api/v1/communications/webhooks/twilio/whatsapp` *(Twilio unused/legacy)*
- **Node:** `Forward Twilio Status With Signature` → `<PUBLIC_API_URL>/api/v1/communications/webhooks/twilio/status` *(Twilio unused/legacy)*
- **Node:** `Forward ElevenLabs Decision With HMAC` → `<PUBLIC_API_URL>/api/v1/communications/webhooks/elevenlabs/decision` *(voice deferred)*
- **Node:** `Forward ElevenLabs Post-Call With HMAC` → `<PUBLIC_API_URL>/api/v1/communications/webhooks/elevenlabs/post-call` *(voice deferred)*

### `06_communication_error_handler.json` — ID: `PC6tRjVuwOOkIwH8` *(already active)*
- **Node:** `Escalate Failure To Backend` → `<PUBLIC_API_URL>/internal/communications/escalation`

### `10_officer_staff_communication.json` — ID: `6p1vRiT5kr47DLo2`
- **Node:** `Resolve Officer From Backend` → `<PUBLIC_API_URL>/internal/communications/resolve-dispatch`

### `11_field_personnel_communication.json` — ID: `D65s9hcN3Fzzcvlg`
- **Node:** `Resolve Field Delegate From Backend` → `<PUBLIC_API_URL>/internal/communications/resolve-dispatch`

---

## 5. External Provider Dashboard Callbacks

| Provider | Setting Location | URL to Register After Deployment | Notes |
|---|---|---|---|
| **Meta WhatsApp Cloud API** | Meta App → WhatsApp → Configuration → Webhook | **Direct (recommended):** `<PUBLIC_API_URL>/api/v1/whatsapp/webhooks/meta`<br>**Or via n8n (`05`):** `<N8N_BASE_URL>/webhook/loksuno-meta-whatsapp` | Subscribe to `messages`; verify token must match `META_WHATSAPP_VERIFY_TOKEN`; raw-body `X-Hub-Signature-256` validated with `META_WHATSAPP_APP_SECRET` |
| **Meta WhatsApp Templates** | Meta WhatsApp Manager → Message Templates | N/A | Ensure `loksuno_case_update` and `loksuno_contracter_task` (exact spelling, `en`) are **APPROVED** (recommend `UTILITY` category); attach a real production business sender number |
| **Google Cloud Console (OAuth2)** | APIs & Services → Credentials → OAuth 2.0 Client | Authorized redirect URI: `<PUBLIC_APP_URL>/admin/ai-employees/gmail/callback`<br>Authorized JavaScript origin: `<PUBLIC_APP_URL>` | Needed for Gmail OAuth2 mailbox reconnection from deployed admin UI |
| **Supabase Auth** | Supabase Dashboard → Authentication → URL Configuration | Site URL: `<PUBLIC_APP_URL>`<br>Redirect URLs: `<PUBLIC_APP_URL>/**` | Allows login/password-reset/email-confirm redirects to deployed frontend |
| **Twilio** *(if re-enabled for voice later)* | Phone Numbers / Messaging Webhook | Status Callback: `<PUBLIC_API_URL>/api/v1/communications/webhooks/twilio/status` | Automated contractor calling remains disabled until explicitly approved |
| **ElevenLabs** *(if re-enabled later)* | Conversational AI → Webhooks / Tools | Decision: `<PUBLIC_API_URL>/api/v1/communications/webhooks/elevenlabs/decision`<br>Post-call: `<PUBLIC_API_URL>/api/v1/communications/webhooks/elevenlabs/post-call` | Requires `ELEVENLABS_WEBHOOK_SECRET` |

---

## 6. Post-Deployment Verification Order

1. Deploy FastAPI (`<PUBLIC_API_URL>`) and frontend (`<PUBLIC_APP_URL>`) over HTTPS.
2. Verify `GET <PUBLIC_API_URL>/health` and `GET <PUBLIC_API_URL>/api/v1/communications/readiness`.
3. Update all 8 n8n workflows above with `<PUBLIC_API_URL>`, re-run `n8n` validation, and activate eligible Email/WhatsApp workflows (`00`, `01`, `02`, `03`, `04`, `05`, `10`, `11`, `12`, `13`; keep automated voice disabled).
4. Set `COMMUNICATION_ORCHESTRATOR_MODE=n8n` and `APP_ENV=production` (and verify strict-profile allowlist & production Meta sender number before opening to all citizens).
5. Register the Meta WhatsApp webhook (`messages` field) and verify the GET challenge returns HTTP `200` `text/plain`.
6. Submit one test grievance and verify end-to-end:
   - Citizen receives Email + WhatsApp containing `<PUBLIC_APP_URL>/track?ref=...&token=...` and page loads live timeline.
   - Officer clicks **Accept for Processing** → real `app.contractor_assignments` row created → worker receives Email + WhatsApp with portal link & verify-work link.
   - Worker clicks/replies `ACCEPT` → assignment moves to `ACCEPTED`, citizen receives update (no worker name leaked), worker receives confirmation Email + WhatsApp with `<PUBLIC_APP_URL>/contractor/respond?...&step=verify#verify-work`.
   - Worker uploads BEFORE & AFTER photos (150 m EXIF GPS verified) → officer approves → citizen receives signed `<PUBLIC_APP_URL>/receipt?ref=...&token=...` link.
7. Apply pending hosted Supabase migrations (`app.webhook_hmac_replays`, `app.emit_outbox_event_secure`, `app.resolve_notification_contact`) only after explicit approval & backup.
