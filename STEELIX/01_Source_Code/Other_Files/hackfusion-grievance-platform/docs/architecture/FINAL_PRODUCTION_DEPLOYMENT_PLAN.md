# LokSuno Stage 4 — Final Production Deployment & Cutover Plan

Date: `2026-12-29`
Current active state: **`COMMUNICATION_ORCHESTRATOR_MODE=python`**, **`EMAIL_DELIVERY_MODE=disabled`**, **0/24 n8n workflows active**.

## Staged Cutover Gates (Single Delivery Owner Per Event & Channel)

| Stage | Mode / Scope | Delivery Owner | Min Sample Size | Exit / Advancement Thresholds | Rollback Triggers |
|---|---|---|---|---|---|
| **Stage A — Python** *(Current)* | `MODE=python` | Existing Python | Baseline | Health `>=99.9%`, zero critical errors | N/A |
| **Stage B — Shadow (48h)** | `MODE=shadow`; canonical `00`–`11` active with `delivery_mode='sandbox'` | Python sends; n8n logs routing only | >= 50 synthetic/shadow events across citizen, officer, field, contractor | `0` cross-audience leaks, `0` HMAC `401`/`409` mismatches, `100%` consent match vs Python | Any PII leak, any real send from shadow, error rate `>=2%` |
| **Stage C — Limited Canary (24–72h)** | Single approved department + explicitly allowlisted verified team recipients | n8n owns canary scope ONLY; Python excluded from canary events | >= 25 real allowlisted events | `>=99%` delivery success, `0` duplicates, `100%` callback sig pass | Any duplicate delivery, unauthorized send, or `FAILED >= 5%` |
| **Stage D — Gradual Expansion** | Dept-by-dept: `25%` → `50%` → `100%` (min 24h per step) | n8n | >= 100 events/step | Error rate `<1%`, retry rate `<5%`, backlog `<50`, p95 publish lag `<60s` | Backlog `>200` or oldest `>15m`, `FAILED >=5%` over 15m |
| **Stage E — Full Production** | Explicit approval required | n8n (Resend/Twilio/ElevenLabs) | Ongoing | Same SLA thresholds | Keep `MODE=python` rollback path intact |

## Deployment Sequence (Only After Explicit Approval)
1. Complete Stage 1 hosted staging + Stage 3 live HTTPS acceptance first.
2. Deploy FastAPI behind TLS with explicit `FORWARDED_ALLOW_IPS=<verified proxy CIDR>` (never `*`) and trusted `PUBLIC_API_BASE_URL` so `X-Twilio-Signature` is immune to spoofed headers.
3. Replace `https://REPLACE_WITH_PUBLIC_API_BASE_URL` in canonical workflows `00, 02, 03, 04, 05, 06, 10, 11` and re-audit via MCP.
4. Archive or disable the 12 `STAGING - ...` workflows before opening production canary.
