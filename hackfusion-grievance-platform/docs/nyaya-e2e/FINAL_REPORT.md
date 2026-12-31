# LokSuno Nyaya — Final E2E Verification & Test Report

**Branch:** `crime`  
**Flags:** All production Nyaya flags remain `False` by default (`nyaya_module1..5_enabled=False`, `nyaya_live_referrals_enabled=False`). Live external communications remain disabled.

---

## 1. Exact Test Results

| Suite | Result | Details |
| --- | --- | --- |
| Nyaya unit, contract & live Postgres integration (`pytest`) | **52 passed** | `test_nyaya_module1.py` – `test_nyaya_module5.py` + `test_nyaya_postgres_integration.py` (`60.92s`). Includes least-privilege `loksuno_service_worker` checks, distinct-identity RLS, fresh-instance recovery across all 6 services, concurrent callback dedupe, atomic rollback on failed state update, and 6-service DB outage fail-safe. |
| Frontend production build (`npm run build`) | **PASS** | `tsc -b && vite build` (`✓ built in 1.18s`, 488 modules). |
| Sahayak routing check (`evaluate_nyaya_routing`) | **PASS** | Workplace sexual harassment → `SENSITIVE_LEGAL` / `TIER_3_PROTECTED`; ordinary pothole → `ORDINARY_MUNICIPAL` / `TIER_2_ASSISTED`; exposed electrical wire → `ORDINARY_MUNICIPAL` / `TIER_2_ASSISTED`. |
| 4-Account Playwright Chromium E2E (isolated local Supabase) | **PASS** | Citizen submits `NY-2026-815C2A60` (no photo/GPS) → Admin assigns authorized officer → Unrelated officer denied (`403`/`403`) → Officer runs Legal Assistant, approves, dispatches simulated referral, records & verifies outcome → Citizen sees verified outcome & requests appeal assistance → Admin console exposes zero confidential complaint text (`confidential_text_leaked: false`). |

### Reproducible E2E Spec & Synthetic Screenshots
- Spec (credential-free, reads `NYAYA_E2E_*` from environment): [`frontend/tests/e2e/nyaya.spec.ts`](../../frontend/tests/e2e/nyaya.spec.ts)
- Screenshots (synthetic local data only):
  - `screenshots/01_citizen_nyaya_submitted.png`
  - `screenshots/02_officer_nyaya_workspace.png`
  - `screenshots/03_citizen_outcome_appeal.png`
  - `screenshots/04_admin_nyaya_console.png`

---

## 2. E2E Bug Fixes Included in This Commit
1. `frontend/src/features/nyaya/nyayaApi.ts` — read `intake_enabled` from `/nyaya/health`, unwrap `{ cases: [...] }` from `/my-assigned-cases`, and call `/recommendations/{id}/decision`.
2. `frontend/src/features/nyaya/NyayaCitizenPage.tsx` — check `intake_enabled`.
3. `frontend/src/features/nyaya/NyayaOfficerWorkspacePage.tsx` — check `intake_enabled` and `PENDING_OFFICER_APPROVAL`.
4. `frontend/src/features/nyaya/NyayaAdminPage.tsx` — create referral partners as `verification_status: 'PENDING_REVIEW'` and `is_active: false` (never auto-verified without authorized review).
5. `backend/app/features/nyaya/pg_store.py`, `assignment.py`, `assistant.py` — replaced remaining in-memory reads in `assign_case()`, `list_officer_assigned_cases()`, `generate_recommendation()`, and `decide_recommendation()` with authoritative PostgreSQL queries.

---

## 3. Disposable Local Migration Replay vs Deployed Migration History

> **Important:** The local replay workdir used for isolated Docker Supabase testing is **completely separate** from the deployed hosted Supabase migration ledger (`supabase_migrations.schema_migrations`, 91 rows). **Zero remote DDL or ledger edits were executed.**

### Deployed Hosted-Only Migrations Recovered Read-Only for Local Replay
- `20261228000100_twilio_whatsapp_fieldwork.sql` — canonical 7 tables (`whatsapp_dispatches`, `whatsapp_dispatch_attempts`, `whatsapp_inbound_attachments`, `whatsapp_media_tokens`, `whatsapp_service_windows`, `whatsapp_budget_ledger`, `twilio_webhook_events`) plus added columns on `field_contacts`, `field_work_tasks`, and `field_work_communications` (did **not** use competing proposed schemas).
- `20261228000200_whatsapp_service_worker_rls_policies.sql` — exact RLS flags, grants, and policies.
- `20261228000300_supervisor_approval_update_rls.sql` — documented no-op (superseded by supervisor role removal).
- `20261228000810_worker_scoped_history_and_sla_permissions.sql`, `20261228000900_allow_managed_by_v4_dispatch_status.sql`, `20261228001000_worker_historical_embeddings_read.sql` — copied verbatim from `supabase/migrations/proposals/`.

### Duplicate Local Timestamps Disambiguated Only in Disposable Replay
- `20261228000500_remove_supervisor_role.sql` → `20261228000510`
- `20261228000600_worker_system_audit_event_rpc.sql` → `20261228000610`
- `20261229000200_production_comms_rls_and_outbox_hardening.sql` → `20261229000210`
- `20261228000800_worker_scoped_history_and_sla_permissions.sql` → `20261228000810`

All **111/111** migrations including all **7 Nyaya migrations** (`20261231000100` – `20261231000700`) replayed cleanly on isolated local Supabase (`127.0.0.1:54322`). Repo `supabase/migrations/` and hosted Supabase remain untouched.
