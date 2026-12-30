# LokSuno Stage 4 — Final Production Security & Provider Audit

Date: `2026-12-29`
**Zero secret values printed.**

## Security Controls Matrix

| Control | Classification | Notes |
|---|---|---|
| `ENABLE` + `FORCE ROW LEVEL SECURITY` (`147/147` local `app.*`) | **Verified ready** (local) | Hosted verification pending `20261229000200` + `20261229000300` |
| Dedicated HMAC replay ledger (`app.webhook_hmac_replays`) + pruning | **Verified ready** (local) | Isolated from `app.outbox_events`; `409 Conflict` on tampered replay; `anon=False, authenticated=False, worker=True` |
| Transactional outbox RPC (`app.emit_outbox_event_secure`) | **Verified ready** (local) | Strict event allowlist + forbidden PII key rejection |
| Outbound `X-LokSuno-Signature` + defense-in-depth `X-HackFusion-Webhook-Secret` | **Verified ready** (real HTTP test) | Static header never treated as equivalent to HMAC-SHA256 |
| Reverse-proxy & Twilio anti-spoofing (`--forwarded-allow-ips` + `PUBLIC_API_BASE_URL`) | **Verified ready** (code + test) | Wildcard `*` removed; spoofed `X-Forwarded-Host` rejected with `401` |
| ElevenLabs HMAC-SHA256 callback verification | **Implemented but not externally verified** | Needs `ELEVENLABS_WEBHOOK_SECRET` set locally & in host secrets |
| Citizen automated voice-call hard block | **Verified ready** | Blocked in backend, router `01`, canonical `09`, and staging `SJ1uOCzdQhCST1fo` |
| n8n execution-data retention (`saveDataSuccessExecution/ErrorExecution="none"`) | **Verified ready** (all 24 workflows) | Zero `$env.*`, zero SMTP nodes, zero embedded secrets |
| Credential rotation (`N8N_access_Token`, `RESEND_API_KEY`, `TWILIO_AUTH_TOKEN`, `ELEVENLABS_API_KEY`, `N8N_WEBHOOK_SECRET`, `COMMUNICATIONS_INTERNAL_TOKEN`) | **Waiting for user action** | Rotate in each provider dashboard & update **both** `.env` / `backend/.env` / host secrets / n8n Credentials UI (`LokSuno ElevenLabs` header must be `xi-api-key`) |
| Resend sending domain (`SPF`, `DKIM`, `DMARC`, sender identity) | **Waiting for user action** | Not externally verified; keep `EMAIL_DELIVERY_MODE=disabled` and `onboarding@resend.dev` |
| Canonical `LLM_API_KEY` (2 distinct) & E.164 `TWILIO_PHONE_NUMBER` (2 distinct non-E.164) | **Waiting for user action** | Present in both `.env` and `backend/.env` |

## Provider Dashboard Rotation Steps (User Action)
1. **n8n Cloud:** Settings → MCP Access → revoke old token, generate fresh token, update `C:\Users\ASUS\.gemini\config\mcp_config.json`, remove `N8N_access_Token` from `.env` and `backend/.env`.
2. **Resend:** API Keys → rotate key → Domains → verify domain (`SPF`/`DKIM`/`DMARC`) → update n8n `LokSuno Resend API` (`Authorization: Bearer <new_key>`).
3. **Twilio:** Console → rotate Auth Token → confirm approved E.164 voice & WhatsApp sender → update n8n `LokSuno Twilio` + host secrets.
4. **ElevenLabs:** Rotate API key → confirm `LokSuno ElevenLabs` header name is `xi-api-key` → generate webhook signing secret (`ELEVENLABS_WEBHOOK_SECRET`).
5. **Internal tokens:** Regenerate `COMMUNICATIONS_INTERNAL_TOKEN` & `N8N_WEBHOOK_SECRET` in host Secret Manager; update n8n `LokSuno Backend API` (`QCs0ddl5yoTKsHI2`).
