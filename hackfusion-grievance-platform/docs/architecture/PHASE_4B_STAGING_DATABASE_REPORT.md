# Phase 4B — Staging Database Report

Date: `2026-12-29`

## 1. Staging Database Identity & Isolation

- **Host:** `127.0.0.1:54322` (Docker container `supabase_db_hackfusion-grievance-platform`, internal IP `172.18.0.12:5432`)
- **Database:** `postgres` (local isolated Supabase PostgreSQL 17 — **NOT** hosted production Supabase)
- **Hosted production Supabase:** Completely untouched (`0` queries, `0` migrations applied).
- **Synthetic state:** `app.departments` has `0` rows; `app.outbox_events` has `0` rows (zero production PII copied into staging).

## 2. Schema Baseline & Migration History

- **Total applied local migrations:** `78`
- **Phase 1A applied locally:** `20261229000200_production_comms_rls_and_outbox_hardening`
- **Phase 1B applied locally:** `20261229000300_force_rls_live_tables_hardening`
- **Schema delta vs hosted baseline:** `146` local `app.*` tables vs `165` hosted `app.*` tables (due to the 11 missing historical applied migration files `20261228000100–20261229000100`, which were NOT invented or recreated).

## 3. Verified Security Posture (`127.0.0.1:54322`)

| Invariant | Verified Value |
|---|---|
| `app.*` tables with `ENABLE ROW LEVEL SECURITY` | `146 / 146` |
| `app.*` tables with `FORCE ROW LEVEL SECURITY` | `146 / 146` |
| `app.outbox_events` RLS / FORCE RLS | `(True, True)` |
| `app.department_mailbox_secrets` RLS / FORCE RLS | `(True, True)` |
| `app.department_mailbox_oauth_states` RLS / FORCE RLS | `(True, True)` |
| `app.consent_records` RLS / FORCE RLS | `(True, True)` |
| `loksuno_service_worker` privileges | `rolsuper=False, rolbypassrls=False` |
| `app.resolve_notification_contact(uuid)` | `SECURITY DEFINER=True`, `anon=False`, `authenticated=False`, `loksuno_service_worker=True` |
| `app.staff_assignments` role check (Option A) | `role IN ('officer', 'supervisor', 'admin')` |
| Single active assignment constraint | `uq_grievance_single_active_assignment` present |

## 4. Hosted Staging Supabase Status

- **Blocked on external provisioning:** No separate hosted staging Supabase project exists yet. Production was NOT substituted as staging.
