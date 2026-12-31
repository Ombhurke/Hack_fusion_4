# Dev A — Task A0 / P0: Migration Reconciliation & Versioned Policy Contract

**Branch:** `new-update-dev-A` (branched from merged `master` `d7d9dff`)  
**Mode:** Strictly read-only hosted audit — zero ledger edits, zero destructive mutations.

---

## 1. Local vs Hosted Migration Ledger Comparison

| Metric | Count |
| --- | ---: |
| Local SQL files in `supabase/migrations/` | 88 |
| Unique local timestamp versions | 86 |
| Hosted rows in `supabase_migrations.schema_migrations` | 87 |
| Unique hosted timestamp versions | 87 |

### Duplicate Local Timestamps (P0 Stop Sign)
1. **`20261228000500`** (2 files):
   - `20261228000500_citizen_profile_onboarding_and_verification.sql`
   - `20261228000500_remove_supervisor_role.sql`
2. **`20261228000600`** (2 files):
   - `20261228000600_officer_command_center_v2.sql`
   - `20261228000600_worker_system_audit_event_rpc.sql`

> **Actual Hosted Schema Verification (Read-Only):** All four files' target schema objects **already exist** on hosted Supabase:
> - `app.user_profiles` has all 4 onboarding columns (`email_verified`, `phone_verified`, `profile_complete`, `home_district_jurisdiction_id`).
> - `app.staff_assignments` has **0** CHECK constraints referencing `supervisor`.
> - `app.public_safety_assets` exists.
> - `app` has **1** `*system_audit*` RPC function.

### Local-Only Timestamps (Absent from Hosted Ledger)
| Timestamp | File | Actual Schema Presence on Hosted DB |
| --- | --- | --- |
| `20261227000500` | `20261227000500_durable_agent_memory_and_provider_budgets.sql` | **Present** (`app.agent_memory_records`, `app.provider_rate_policies`, `app.provider_budget_windows`) |
| `20261228000400` | `20261228000400_v4_atomic_ownership_prevent_duplicate_legacy_dispatch.sql` | **Present** (`app.dispatch_grievance_to_department_employee_in_tx`, `app.reconcile_legacy_dispatch_for_v4_thread`) |
| `20261228000700` | `20261228000700_group3_contractor_automation.sql` | **Present** (`app.contractor_assignments`, `app.contractor_communication_logs`, `app.contractor_completion_evidence`) |
| `20261230000100` | `20261230000100_policy_updates_v2_v4.sql` | **Present** (`app.policy_snapshots`, `app.policy_intake_fields`, `app.policy_local_rules`) |

### Hosted-Only Timestamps (Absent from Local `supabase/migrations/`)
| Timestamp | Hosted Migration Name |
| --- | --- |
| `20261228000100` | `twilio_whatsapp_fieldwork` |
| `20261228000200` | `whatsapp_service_worker_rls_policies` |
| `20261228000300` | `supervisor_approval_update_rls` *(legacy name — superseded by supervisor removal)* |
| `20261228000900` | `allow_managed_by_v4_dispatch_status` |
| `20261228001000` | `worker_historical_embeddings_read` |

---

## 2. Roles, Constraints & RLS Verification (Read-Only)

- **Roles:**
  - `anon`: `rolsuper=false`, `rolbypassrls=false`
  - `authenticated`: `rolsuper=false`, `rolbypassrls=false`
  - `loksuno_service_worker`: `rolsuper=false`, `rolbypassrls=false`
- **Role CHECK constraints:**
  - `app.staff_assignments.role`: `ARRAY['officer', 'admin']` (plus officer requires non-null `jurisdiction_id`).
  - `app.role_permissions.role`: `ARRAY['citizen', 'officer', 'admin']`.
  - Supervisor role remains completely removed.
- **RLS Enabled on Core Tables:** `category_master`, `contractor_assignments`, `departments`, `grievances`, `jurisdictions`, `platform_admins`, `policy_intake_fields`, `policy_local_rules`, `policy_snapshots`, `staff_assignments`, `work_orders` — **all `rowsecurity = true`**.
- **Tables in `app` with `rowsecurity = false` (2):**
  - `app.department_mailbox_oauth_states` — grants restricted strictly to `loksuno_service_worker` and `postgres` (no `anon` or `authenticated` grants).
  - `app.department_mailbox_secrets` — grants restricted strictly to `loksuno_service_worker` and `postgres` (no `anon` or `authenticated` grants).

---

## 3. Forward-Only Reconciliation Proposal (No Manual Ledger Repair)

1. **Do NOT manually edit or delete rows in `supabase_migrations.schema_migrations`** and do NOT rename already-applied local migration files without team sign-off.
2. **Coordinate one migration owner** before running `supabase db push` in the future.
3. **Export read-only SQL snapshots** of the 5 hosted-only migration bodies (from `supabase_migrations.schema_migrations` / `pg_dump --schema-only`) into `supabase/migrations/proposals/` for audit traceability — especially verifying `20261228000300` has no active supervisor policies left after `20261228000500_remove_supervisor_role.sql`.
4. **Reset seed prerequisites (verified order):**
   1. Baseline `data/source/` (`department_directory`, `grievance_category_master`, `mock_grievance_history` [800 rows])
   2. `app.provider_rate_policies` + `app.agent_templates`/`app.agent_template_versions` (`civic_grievance_coordinator`)
   3. Nanded 16 taluka PostGIS boundaries + Maharashtra LGD jurisdictions (linking `TALUKA-MAHUR` LGD `4095`)
   4. `import_policy_updates.py --sequence V2 V3 V4 --apply` (leaves `V4` active with full snapshot history)
5. **Policy for `department_mailbox_*`:** Either keep worker-only grants + add explicit RLS with `loksuno_service_worker` policy in a reviewed forward-only migration so `app` achieves 100% RLS coverage.

---

## 4. Isolated `app/features/versioned_policy/` Contract Layer

Created without duplicating catalog or CSV logic:
- [contracts.py](../../backend/app/features/versioned_policy/contracts.py) — frozen typed models (`PolicySnapshotDescriptor`, `PolicyProvenance`, `EffectivePolicyDecision`, `PolicyDiffEntry`, `PolicyImpactSimulationResult`, `PolicyActivatedEvent`, `IncidentSnapshot`), deterministic `compute_snapshot_id`, and strict protection invariants (sensitive/identity-hiding/local-`require_review` can never permit `auto_resolution_allowed=True`).
- [registry.py](../../backend/app/features/versioned_policy/registry.py) — thin wrapper delegating V1 to `import_source_data.load_and_validate_sources` and V2–V4 to `policy_update_service.validate_policy_snapshot_dir`, plus read-only `load_active_db_policy_pointer(conn)`.
