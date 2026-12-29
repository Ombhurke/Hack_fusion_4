# Phase 4A — Environment Variable, Credential & Deployment Readiness Audit

Date: `2026-12-29`
**Zero secret values are printed in this document.**

## 1. Environment Variable Map (Key Names & Consumers Only)

| Variable | Local `.env` State | Consumers | Required in Production? | Action Needed |
|---|---|---|---|---|
| `APP_ENV` | Present | `config.py`, `main.py`, `service.py` | Yes (`production`) | Set per environment |
| `DATABASE_URL` | Present | `database.py`, `postgres_repository.py`, `recipient_resolver.py` | Yes | Confirm TLS & least-privilege worker role |
| `COMMUNICATION_ORCHESTRATOR_MODE` | Defaults `python` | `config.py`, `outbox_publisher.py`, `main.py` | Yes | Keep `python` until go-live approval |
| `N8N_BASE_URL` | Check/add (`https://grievance.app.n8n.cloud`) | `config.py`, `validate_production_communications_config()` | Yes (non-local HTTPS) | Confirm present in production host |
| `N8N_WEBHOOK_URL` | Present (`.../webhook/hackfusion/communications`) | `n8n_client.py` | Yes (when mode != `python`) | Keep canonical path; HTTPS required |
| `N8N_WEBHOOK_SECRET` | Present (len=44) | `n8n_client.py`, `security.py`, `service.verify_inbound_webhook()` | Yes (>=16 chars) | Rotate if previously exposed; backend-only (not in n8n Code nodes) |
| `COMMUNICATIONS_INTERNAL_TOKEN` | Present (rotated len=43) | `router._require_internal_auth()` | Yes (>=16 chars) | Confirm `LokSuno Backend API` (`QCs0ddl5yoTKsHI2`) in n8n matches exact rotated token |
| `COMMUNICATIONS_ACTION_TOKEN_SECRET` | Present (len=44) | `security.issue_action_token()` / `verify_action_token()` | Yes (>=16 chars) | Keep backend-only |
| `PUBLIC_API_BASE_URL` | **Missing in `.env`** (defaults `http://127.0.0.1:8000`) | `config.py`, `service.py`, action links | Yes (non-local HTTPS) | Deploy FastAPI behind HTTPS and configure real URL |
| `PUBLIC_APP_BASE_URL` | **Missing in `.env`** (defaults `http://localhost:5173`) | `config.py`, `validate_production_communications_config()` | Yes (non-local HTTPS) | Configure deployed frontend HTTPS URL |
| `RESEND_API_KEY` | Present (len=38) | n8n credential `LokSuno Resend API` (`desoJ9wNgQumSiA7`) | Yes (in n8n) | Rotate if exposed in screenshots |
| `RESEND_FROM_EMAIL` | Present (len=25) | `config.py` / Resend workflow | Yes (verified domain) | Verify domain SPF/DKIM/DMARC before replacing `onboarding@resend.dev` |
| `EMAIL_DELIVERY_MODE` | **Missing** (defaults `disabled`) | `config.py`, `notifications/service.py` | Yes (`live` or `disabled`; `sandbox` forbidden in prod) | Keep `disabled` / `sandbox` until go-live |
| `TWILIO_ACCOUNT_SID` / `TWILIO_AUTH_TOKEN` | Present | `router.py` (`X-Twilio-Signature`), n8n `LokSuno Twilio` | Yes (for WA/Voice) | Rotate `TWILIO_AUTH_TOKEN` if exposed |
| `TWILIO_WHATSAPP_FROM` | Present (len=21) | `config.py`, `08_whatsapp_delivery.json` | Yes (for WA) | Confirm approved WhatsApp sender (`whatsapp:+...`) |
| `TWILIO_PHONE_NUMBER` | **DUPLICATE (2 distinct values: len=10, len=12)** | `config.py`, outbound Twilio config | Yes (E.164 `+...`) | **User decision required:** neither len=10 nor len=12 starts with `+91` (len=13). Verify provisioned Twilio number in Twilio Console and retain one E.164 value. |
| `ELEVENLABS_AGENT_ID` / `ELEVENLABS_AGENT_PHONE_NUMBER_ID` | Present | `config.py`, `09_phone_ai_voice_delivery.json` | Yes (for Voice) | Verify outbound calling enabled |
| `ELEVENLABS_WEBHOOK_SECRET` | **Missing** | `router.py` (`ElevenLabs-Signature`) | Yes (for Voice callbacks) | Create in ElevenLabs webhook settings and save locally + in host secrets |
| `LLM_API_KEY` | **DUPLICATE (2 distinct values, both len=53)** | AI modules | Yes | **Preserved intentionally:** values differ. Confirm which key is active/valid and remove the obsolete entry locally. |
| `N8N_Server_URL` / `N8N_access_Token` | Present in local `.env` | Temporary MCP setup only | **NO** (delete from `.env` once rotated) | Keep MCP config solely in `C:\Users\ASUS\.gemini\config\mcp_config.json`; rotate token |

## 2. n8n Cloud Credentials Rotation Checklist (Names Only)

| Credential Name | Cloud ID | Format Check | Rotation Action |
|---|---|---|---|
| `LokSuno Backend API` | `QCs0ddl5yoTKsHI2` | `httpHeaderAuth` (`Authorization: Bearer <token>`) | Verify matches current rotated `COMMUNICATIONS_INTERNAL_TOKEN` (used by `02, 03, 04, 06, 10, 11` and `00` HMAC verifier) |
| `LokSuno Resend API` | `desoJ9wNgQumSiA7` | `httpHeaderAuth` (`Authorization: Bearer <RESEND_API_KEY>`) | Rotate key in Resend Dashboard -> API Keys; update credential in n8n UI |
| `LokSuno Twilio` | `VA4mu8akW4zSPgMt` | `twilioApi` (Account SID + Auth Token) | Rotate Auth Token in Twilio Console if exposed; update in both `.env` and n8n UI |
| `LokSuno ElevenLabs` | `tdoBQ5YUmdYUTJ7V` | `httpHeaderAuth` (`xi-api-key: <key>`) | Confirm header name is `xi-api-key` (NOT `Authorization: Bearer`); rotate if exposed |
| `Header Auth account` | `KgznHmNPYz8qQfpf` | `httpHeaderAuth` (`X-HackFusion-Webhook-Secret`) | Legacy defense-in-depth layer 1 only; NOT equivalent to HMAC-SHA256 |
| `LokSuno Email SMTP` | `Ycg3bk8Xi3JHeb7P` | `smtp` | Superseded by Resend; not referenced by any workflow |

## 3. Public HTTPS FastAPI Deployment Readiness

- **Existing hosting config:** None found (`infrastructure/deployment/` contains only `.gitkeep`).
- **Required configuration when deploying FastAPI behind HTTPS (e.g., Render / Railway / Fly.io / Cloud Run):**
  1. Run Uvicorn with `--proxy-headers --forwarded-allow-ips='*'` (or exact reverse-proxy IP) so `Twilio` `X-Twilio-Signature` sees the true `https://` URL.
  2. Configure health check path `/health` and readiness check `/api/v1/communications/readiness` (boolean-only, zero secrets).
  3. Set `CORS_ORIGINS` strictly to your deployed HTTPS frontend origin (no `*`).
  4. Replace `https://REPLACE_WITH_PUBLIC_API_BASE_URL` across workflows `02`, `03`, `04`, `05`, `06`, `10`, `11`, and `00` (`Verify HMAC With Backend`).
  5. Confirm `n8n` Cloud can reach `/internal/communications/verify-webhook` and `/internal/communications/resolve-dispatch` over TLS 1.2+.

## 4. Resend Domain & DNS Checklist (Not Yet Verified)

In Resend Dashboard -> **Domains** -> Add your verified sending domain and publish:
- **DKIM:** CNAME/TXT records exactly as generated by Resend.
- **SPF:** TXT/MX record on Resend's bounce subdomain (`send.<domain>`).
- **DMARC:** `_dmarc.<domain>` TXT record (`v=DMARC1; p=none; rua=mailto:<dmarc-inbox>` initially, then tighten to `quarantine`/`reject`).
- Keep `onboarding@resend.dev` and `delivery_mode: 'sandbox'` until Resend reports **Verified**. Do **not** claim verified beforehand.
