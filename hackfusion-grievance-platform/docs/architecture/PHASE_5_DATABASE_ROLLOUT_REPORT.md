# Phase 5 — Production Database Rollout Report

Date: `2026-12-29`
**Hosted production Supabase status: UNTOUCHED (no migrations applied).**

## 1. Exact Pending Migrations Requiring Explicit Approval

| Version | File | Purpose | Local Verification |
|---|---|---|---|
| `20261229000200` | `supabase/migrations/20261229000200_production_comms_rls_and_outbox_hardening.sql` | Mailbox secrets/OAuth `REVOKE`+`FORCE RLS`; `outbox_events` & `consent_records` worker policies; deny-all dormant `public_rate_limits`/`public_security_events`; `app.resolve_notification_contact(uuid)` RPC; 6 call-audit cols on `contractor_assignments`; `uq_grievance_single_active_assignment`; Option A `staff_assignments_role_check` | Passed on `127.0.0.1:54322` (`test_phase1a_rls_and_migrations.py`) |
| `20261229000300` | `supabase/migrations/20261229000300_force_rls_live_tables_hardening.sql` | Individual `FORCE ROW LEVEL SECURITY` hardening across 28 targeted live tables | Passed on `127.0.0.1:54322` (`test_phase1b_rls_and_migrations.py`, `146/146` forced) |

## 2. Historical Migration Delta Warning

- Hosted baseline contains `165` `app.*` tables; local repo misses 11 historical applied migration SQL files (`20261228000100–20261229000100`), so local has `146` tables (e.g., `app.contractor_communication_logs` is absent locally).
- **Mandatory check before applying to hosted production:** Export full hosted schema-only snapshot + PITR backup, verify zero duplicate active assignments (`SELECT grievance_id, count(*) FROM app.grievance_assignments WHERE is_active GROUP BY 1 HAVING count(*) > 1`), verify zero unexpected `staff_assignments.role` values outside `('officer','supervisor','admin')`, and rehearse on a cloned **hosted staging** Supabase project first.

## 3. Execution Order (Only After Explicit Approval)

1. Confirm PITR / `pg_dump` backup timestamp and checksum.
2. Record `supabase_migrations.schema_migrations` latest version.
3. Apply `20261229000200` inside maintenance window; run read-only RLS/ACL/RPC smoke queries.
4. Apply `20261229000300`; confirm `loksuno_service_worker` retains `outbox_events`, `consent_records`, `resolve_notification_contact`, and Gmail OAuth functionality, while `anon`/`authenticated` remain denied.
5. Verify zero errors in API readiness & worker health before advancing to Stage B (Shadow).
