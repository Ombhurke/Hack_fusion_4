# Phase 4B — Rollback & Recovery Plan

Date: `2026-12-29`

## 1. Zero-Risk Current State

Because all 19 n8n workflows are **`active: false` / `not_published`**, `COMMUNICATION_ORCHESTRATOR_MODE=python`, `EMAIL_DELIVERY_MODE=disabled`, and hosted production Supabase is untouched, rollback currently requires no production intervention.

## 2. Rollback Procedures (When Staging or Future Cutover Runs)

1. **Immediate kill-switch (application):** Set `COMMUNICATION_ORCHESTRATOR_MODE=python` and `EMAIL_DELIVERY_MODE=disabled` and restart FastAPI; `OutboxEventPublisher.publish_batch()` immediately returns `0` without claiming any rows.
2. **Immediate kill-switch (n8n Cloud):** Unpublish/deactivate `STAGING - HackFusion Communications Dispatcher` (`v1HiExYynldHAHi3`) or canonical `qPvOXdIZInnHtfsI`. Pre-change backups of the original 4 workflows are preserved in `n8n/backups/phase3/`.
3. **Outbox lease recovery:** `OutboxEventPublisher` automatically reclaims `PENDING` rows whose `_lease_until` has expired (default `120s`) using `FOR UPDATE SKIP LOCKED` and exponential backoff (`min(3600, 2**n * 30)` seconds). Wrong-owner completion writes are fenced out.
4. **Database rollback:** Phase 1A (`20261229000200`) and Phase 1B (`20261229000300`) are verified locally inside rolled-back transactions only; never apply to hosted production without a verified PITR snapshot and staging rehearsal.
5. **`.env` rollback:** Original local `.env` backup is saved at `.env.bak.phase3` (covered by `.env.*` in `.gitignore`).
6. **Staging workflow cleanup:** All 7 staging IDs are recorded in `n8n/backups/phase4b/_staging_ids.json` and can be archived cleanly after live staging tests conclude.
