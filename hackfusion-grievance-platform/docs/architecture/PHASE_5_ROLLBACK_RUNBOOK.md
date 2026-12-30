# Phase 5 — Emergency Rollback Runbook

Date: `2026-12-29`
**RTO Target:** `< 5 minutes`

## Trigger Conditions
- Outbox `FAILED` rate >= 5% over 15 minutes.
- Any duplicate notification to a real citizen/officer/contractor.
- Any unauthorized / cross-jurisdiction / sensitive-data leakage or citizen voice-call attempt.
- Repeated `401` HMAC or callback signature failures.
- Growing `PENDING` backlog > 200 events or oldest > 15 minutes.

## Step-by-Step Rollback to Python Orchestration (No Lost Events)

1. **Freeze outbound n8n dispatch immediately (host env):**
   - Set `COMMUNICATION_ORCHESTRATOR_MODE=python`
   - Set `EMAIL_DELIVERY_MODE=disabled` *(or restore verified Python fallback only if authorized)*
   - Restart FastAPI backend & workflow worker.
   - Effect: `OutboxEventPublisher.publish_batch()` immediately returns `0`; queued events stay durably `PENDING` in `app.outbox_events`.
2. **Deactivate n8n ingress in Cloud (UI or MCP):**
   - Unpublish/deactivate `HackFusion Communications Dispatcher` (`qPvOXdIZInnHtfsI`) and `LokSuno - Inbound Communication Handler` (`hY9jIBwyEsEBjM1T`).
   - Do NOT delete workflows or execution audit history in backend DB.
3. **Verify zero active outbound traffic:**
   - Run queue-depth query from `PHASE_5_MONITORING_AND_ALERTING.md` and confirm `PENDING` count stops draining via n8n and no new `webhook_hmac_verification` rows arrive.
4. **Restore prior workflow JSON if a bad edit caused the incident:**
   - Restore exact pre-change snapshots from `n8n/backups/phase3/` (preserving workflow IDs).
5. **Reconcile stuck leases / in-flight events (read-only audit first):**
   - Inspect `app.outbox_events` rows with `delivery_status='PENDING'` and `_publish_attempts > 1` plus `delivery-status` records before re-enabling any delivery owner, guaranteeing zero double delivery.
6. **Database rollback (only if migration `20261229000200` or `20261229000300` caused an outage):**
   - Restore from verified pre-cutover PITR / `pg_dump` snapshot or apply reviewed compensating SQL inside a maintenance window. Never run ad-hoc `DISABLE ROW LEVEL SECURITY` in production.
7. **Post-incident review:**
   - Record root cause, correlation IDs (zero PII), affected counts, fix, and updated regression test before requesting re-approval to re-enter Stage B (`shadow`).
