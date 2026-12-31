# Final Schema Parity Report

Date: `2026-12-29`

- **Local isolated Supabase PostgreSQL (`127.0.0.1:54322`):** `80` migrations applied locally (`78` prior + `20261229000400_webhook_hmac_replays.sql` + `20261229000500_transactional_outbox_emit_rpc.sql`). **`100%` of `app.*` tables have `ENABLE` + `FORCE ROW LEVEL SECURITY`.**
- **Hosted Supabase baseline (`supabase/baselines/20261229_live_only_catalog_baseline.txt`):** `165` `app.*` tables (`19` live-only tables including `app.contractor_communication_logs`, `app.contractor_assignments`, `app.work_orders`, `app.field_visit_schedules`, `app.citizen_notification_preferences`, etc. originating from 11 missing historical migrations `20261228000100–20261229000100`).
- **Authoritative structure already captured read-only:** Exact column definitions, constraints, indexes, and RLS policies for all 19 live-only tables (including `app.contractor_communication_logs` — 17 columns, `rls=True, force=False`, 2 policies) are preserved inside `supabase/baselines/20261229_live_only_catalog_baseline.txt`.
- **Policy honored:** No speculative migration files were invented for missing historical migrations; hosted production Supabase was NOT modified. Full read-only `pg_dump --schema-only` archive of hosted Supabase should be taken prior to hosted staging rehearsal.
