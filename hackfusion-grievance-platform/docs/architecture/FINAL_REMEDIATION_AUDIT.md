# Final Remediation Audit

Date: `2026-12-29`
Branch: `feat/phase0-comms-reconciliation`

## Blockers Resolved in This Remediation Pass

1. **Transactional domain event wiring (was missing in Phase 4A/4B):** Added least-privilege `SECURITY DEFINER` RPC `app.emit_outbox_event_secure(...)` (`20261229000500_transactional_outbox_emit_rpc.sql`) and `try_emit_domain_event_in_tx()`, wired atomically into `grievance_intake_service.py`, `assignments/service.py`, `reassignment/service.py`, `status_transitions/service.py`, and `sla_escalation/service.py`.
2. **Dedicated HMAC replay-protection ledger (was sharing `app.outbox_events`):** Created `app.webhook_hmac_replays` (`20261229000400_webhook_hmac_replays.sql`) with `FORCE ROW LEVEL SECURITY`, worker-only `SELECT/INSERT/DELETE`, 7-day expiry, and `app.prune_expired_webhook_replays()`, plus defense-in-depth exclusion `aggregate_type <> 'webhook_hmac_verification'` in `OutboxEventPublisher.publish_batch()`.
3. **Webhook header-auth mismatch:** Added `n8n_dispatcher_header_secret` in `config.py`, `n8n_client.py`, and `.env.example` so defense-in-depth `X-HackFusion-Webhook-Secret` is sent alongside authoritative `X-LokSuno-Signature` (HMAC-SHA256).
4. **Reverse-proxy & Twilio anti-spoofing:** Replaced `--forwarded-allow-ips=*` in `infrastructure/deployment/Dockerfile.staging` with `${FORWARDED_ALLOW_IPS:-127.0.0.1}`, and updated `_twilio_callback_url()` in `router.py` to reconstruct callback URLs strictly from trusted `PUBLIC_API_BASE_URL` in `production`/`staging` (blocks spoofed `X-Forwarded-Host` attacks).
5. **Live local full-stack execution:** Local Supabase (`54321–54327`), FastAPI (`127.0.0.1:8000`), and Vite frontend (`127.0.0.1:5173`) are running and verified healthy.

## Still Blocked on External Human Actions
- Hosted production deployment URL (`PUBLIC_API_BASE_URL`, `PUBLIC_APP_BASE_URL`), separate hosted staging Supabase project, Resend DNS (`SPF`/`DKIM`/`DMARC`), credential rotation for screenshot-exposed tokens, canonical `LLM_API_KEY` & E.164 `TWILIO_PHONE_NUMBER`, `ELEVENLABS_WEBHOOK_SECRET`, real department contacts, and recovery of the 11 missing historical hosted migrations (`20261228000100–20261229000100`).
