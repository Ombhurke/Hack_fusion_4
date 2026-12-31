# LokSuno Stage 4 — Final Production Database Migration Plan

Date: `2026-12-29`
**Hosted production Supabase (`derkqrxjvjwyhkpbugsf`): UNTOUCHED (zero migrations executed).**

## Exact Pending Migration Set (In Strict Execution Order)

| Order | Version & File | Scope | Local Verified (`127.0.0.1:54322`) | Rollback Feasibility |
|---:|---|---|---|---|
| 1 | `20261229000200_production_comms_rls_and_outbox_hardening.sql` | Mailbox secrets/OAuth `REVOKE`+`FORCE RLS`; `outbox_events` & `consent_records` worker policies; deny-all dormant `public_rate_limits`/`public_security_events`; `app.resolve_notification_contact(uuid)`; 6 call-audit cols on `contractor_assignments`; `uq_grievance_single_active_assignment`; Option A `staff_assignments_role_check` | Passed (`test_phase1a`) | Pre-migration PITR / `pg_dump` restore |
| 2 | `20261229000300_force_rls_live_tables_hardening.sql` | Individual `FORCE ROW LEVEL SECURITY` on 28 targeted live tables | Passed (`test_phase1b`, `147/147` forced) | Compensating `NO FORCE` only if emergency + reviewed |
| 3 | `20261229000400_webhook_hmac_replays.sql` | Dedicated `app.webhook_hmac_replays` table (`FORCE RLS`, worker-only `SELECT/INSERT/DELETE`, 7-day expiry) + `app.prune_expired_webhook_replays()` RPC | Passed (idempotent + `test_final_remediation`) | Additive table — zero breaking impact; safe drop only if unused |
| 4 | `20261229000500_transactional_outbox_emit_rpc.sql` | Least-privilege `SECURITY DEFINER` RPC `app.emit_outbox_event_secure(...)` (`anon=False, authenticated=True, worker=True`, strict allowlist + PII key rejection) | Passed (`test_final_remediation`) | Additive function — `REVOKE`/drop cleanly |

## Historical Schema Gap & Pre-Migration Checks
- Hosted Supabase has `165` `app.*` tables; local has `147` (19 hosted-only tables incl. `app.contractor_communication_logs` from 11 missing historical migrations `20261228000100–20261229000100`). Authoritative catalog snapshot: `supabase/baselines/20261229_live_only_catalog_baseline.txt`.
- **Mandatory before touching production:**
  1. Take full hosted `pg_dump --schema-only` + verify PITR snapshot timestamp.
  2. Rehearse all 4 migrations against a cloned **hosted staging** Supabase project (`loksuno-staging`).
  3. Confirm zero duplicate active assignments and zero `staff_assignments.role` values outside `('officer','supervisor','admin')`.
  4. Verify `app.contractor_communication_logs` columns match `postgres_repository.py` expectations.
