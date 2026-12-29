# LokSuno Stage 4 — Final Disaster Recovery & Rollback Report

Date: `2026-12-29`

| Mechanism | Classification | Verified Evidence / Gap |
|---|---|---|
| Python orchestrator kill-switch (`COMMUNICATION_ORCHESTRATOR_MODE=python`) | **Verified ready** (local) | `OutboxEventPublisher.publish_batch()` immediately returns `0`; pending rows remain durable in `app.outbox_events` |
| Emergency email kill-switch (`EMAIL_DELIVERY_MODE=disabled`) | **Verified ready** (local) | Active in running local stack |
| Outbox lease recovery & exponential backoff | **Verified ready** (local DB) | `FOR UPDATE SKIP LOCKED`, `_lease_until=120s`, wrong-owner fence, `min(3600, 2**n * 30)` s (`test_phase2_outbox_and_resend.py`) |
| Legacy replay-row isolation | **Verified ready** (local DB) | `aggregate_type <> 'webhook_hmac_verification'` + dedicated `app.webhook_hmac_replays` + `prune_expired_webhook_replays()` |
| n8n workflow backups & restoration | **Verified ready** | Original baseline in `n8n/backups/phase3/`; Stage 2 backups in `n8n/backups/stage2/`; canonical exports synced 1:1 in `n8n/workflows/` |
| Local `.env` backup | **Verified ready** | `.env.bak.phase3` (ignored by `.env.*` in `.gitignore`) |
| Hosted DB PITR backup & restore drill | **Blocked** | Requires hosted staging Supabase (`loksuno-staging`) before measuring real restore time |
| Measured hosted rollback RTO (`< 5 min` target) | **Blocked (not measured)** | Target `< 5 min` is a design goal, NOT yet empirically measured on hosted infrastructure |
