# Final HMAC & Webhook Security Report

Date: `2026-12-29`

## 1. Dedicated Replay-Protection Ledger (`20261229000400_webhook_hmac_replays.sql`)

- Table: `app.webhook_hmac_replays` (`event_id PK`, `body_sha256` 64-hex check, `verified_timestamp`, `correlation_id`, `verified_at`, `expires_at = now() + 7 days`).
- `REVOKE ALL` from `PUBLIC`, `anon`, `authenticated`; worker-only `SELECT`, `INSERT`, `DELETE`.
- `ENABLE` + `FORCE ROW LEVEL SECURITY` (`(True, True)` verified locally).
- Automated bounded retention RPC: `app.prune_expired_webhook_replays(p_batch_limit integer DEFAULT 1000)` (`anon=False, authenticated=False, worker=True`).
- Outbox isolation defense-in-depth: `OutboxEventPublisher.publish_batch()` also filters `AND aggregate_type <> 'webhook_hmac_verification'`.

## 2. Full Authentication Chain Verified Over Real HTTP

- `N8nWebhookClient._post_signed()` constructs compact UTF-8 JSON bytes, computes `X-LokSuno-Signature: t=<unix>,v1=<64-hex>` over `f"{ts}." + raw_body`, AND optionally attaches `X-HackFusion-Webhook-Secret` (`N8N_DISPATCHER_HEADER_SECRET`) as defense-in-depth layer 1 (never treated as equivalent to HMAC-SHA256).
- `test_real_http_hmac_chain_and_defense_in_depth_header` sends real HTTP bytes to a local `ThreadingHTTPServer`, captures exact wire bytes, and passes them to FastAPI `POST /internal/communications/verify-webhook` → `200 valid=True, duplicate=False`.
- Replaying same `event_id` + same hash → `200 duplicate=True`. Replaying same `event_id` + different hash → `409 Conflict`.

## 3. Reverse-Proxy & Twilio Anti-Spoofing

- `infrastructure/deployment/Dockerfile.staging`: replaced `--forwarded-allow-ips=*` with configurable `${FORWARDED_ALLOW_IPS:-127.0.0.1}`.
- `backend/app/features/communications/router.py`: `_twilio_callback_url()` reconstructs exact callback URL from trusted `settings.public_api_base_url` + `path` + `query` when `app_env` is `production` or `staging`.
- `test_twilio_callback_rejects_spoofed_forwarded_host`: confirmed spoofed `X-Forwarded-Host: evil.attacker.invalid` signature returns **`401`**, while trusted-URL signature returns **`200 DELIVERED`**.
