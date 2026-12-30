# A+B Unified Migration & Contract Reconciliation Plan

> **Strictly read-only / additive proposal.** No hosted Supabase changes, no blind `supabase db push`, no manual edits to `supabase_migrations.schema_migrations`, and no unapproved role edits.

## 1. Combined Migration State (Base `4bbc8c7`)

| Layer / File | Location | Status | Notes |
| --- | --- | --- | --- |
| `20261227000500_durable_agent_memory_and_provider_budgets.sql` | `supabase/migrations/` | **Applied on hosted (absent from ledger)** | Objects present per Dev A A0 audit. Do not re-run blindly. |
| `20261228000400_v4_atomic_ownership_prevent_duplicate_legacy_dispatch.sql` | `supabase/migrations/` | **Applied on hosted (absent from ledger)** | Atomic V4 ownership RPCs present per A0 audit. |
| `20261228000500_*` (**duplicate prefix**) | `supabase/migrations/` | **P0 stop sign — 2 files share version** | `citizen_profile_onboarding_and_verification.sql` & `remove_supervisor_role.sql`. Both target objects already exist on hosted DB. |
| `20261228000600_*` (**duplicate prefix**) | `supabase/migrations/` | **P0 stop sign — 2 files share version** | `officer_command_center_v2.sql` & `worker_system_audit_event_rpc.sql`. Both target objects already exist on hosted DB. |
| `20261228000700_group3_contractor_automation.sql` | `supabase/migrations/` | **Applied on hosted (absent from ledger)** | `contractor_assignments`, `contractor_communication_logs`, `contractor_completion_evidence` exist. |
| `20261230000100_policy_updates_v2_v4.sql` | `supabase/migrations/` | **Applied on hosted (absent from ledger)** | `app.policy_snapshots` (single-active index), `app.policy_intake_fields`, `app.policy_local_rules`, and `app.grievances.policy_version` exist. |
| `20261230000200_fix_ai_action_approvals_update_grant.sql` | `supabase/migrations/` | **Dev C least-privilege fix (idempotent on hosted)** | Grants `UPDATE (status, decision_note, updated_at, executed_at, execution_result)` on `app.ai_action_approvals` to `authenticated` so fresh DB builds do not fail `SELECT ... FOR UPDATE` with SQLSTATE `42501`. |
| 5 hosted-only timestamps (`20261228000100`, `0200`, `0300`, `0900`, `1000`) | Hosted ledger only | **Read-only export needed** | Especially verify `20261228000300` (`supervisor_approval_update_rls`) leaves zero active `supervisor` policies after `20261228000500_remove_supervisor_role.sql`. |
| `20261229_voice_integration_additive.sql` | `supabase/migrations_proposed/` | **PROPOSED — NOT APPLIED** | Adds `voice_call_suggestions`, `voice_pending_drafts`, `voice_scoped_sessions`, `voice_case_submissions`, `voice_channel_provenance`, `voice_provider_callbacks`. |
| `20261230_dev_b_unified_ownership_additive.sql` | `supabase/migrations_proposed/` | **PROPOSED — NOT APPLIED** | Adds `incident_id`, `v4_task_id`, `policy_version`, `confirmation_waived`, waiver columns on `work_orders`/`contractor_assignments`, `dispatch_origin_kind` + `contractor_assignment_id` on `whatsapp_dispatches`, and `uq_work_order_active_incident`. |

## 2. Recommended Single Forward-Only Sequence (After Team Sign-Off)

1. **Snapshot hosted-only bodies** (read-only) for audit parity; do NOT delete or rewrite existing `schema_migrations` rows or rename already-applied local files.
2. **Assign unique forward timestamps** to proposed migrations (never colliding with existing `20261228*`, `20261230000100`, or Dev C's `20261230000200`):
   - Step A: `20261230000300_voice_integration_additive.sql` (from `20261229_voice_integration_additive.sql`)
   - Step B: `20261230000400_dev_b_unified_ownership_additive.sql` (from `20261230_dev_b_unified_ownership_additive.sql`), **extended** with:
     - `app.whatsapp_dispatches.policy_version text NULL` (so the outbox worker send gate can compare queued row policy version directly against `app.policy_snapshots WHERE is_active = true`, not only check snapshot presence).
     - Dedicated voice consent table (`app.channel_voice_consents`: `user_id`/`contact_id`, `scope`, `e164`, `consented_at`, `revoked_at`, `source_evidence`, RLS restricted strictly to owner/worker — never inferred from WhatsApp opt-in).
     - Typed `app.incident_memberships` read projection / table owned by Dev A (exposing `incident_id`, `grievance_id`, `decision`, `policy_version`, `is_root`, `is_sensitive_redacted`, `updated_at`).
     - Optional RLS policies for `app.department_mailbox_oauth_states` and `app.department_mailbox_secrets` (worker-only) for 100% `app` schema RLS coverage.
   - **Rollback strategy (forward-only):** all Step A/B additions are nullable/defaulted additive columns or new tables, so application rollback works without dropping columns; if a migration itself must be undone on a staging database prior to traffic, drop only the new additive indexes/tables (`uq_work_order_active_incident`, `idx_whatsapp_dispatches_explicit_assignment`, `app.voice_*` tables, `app.channel_voice_consents`) and leave existing grievance/dispatch/policy history intact. Never drop or rewrite `app.policy_snapshots`, `app.grievances`, `app.execution_events`, or `app.audit_events`.
   - **Schema verification checks (run before enabling live providers):** confirm `app.policy_snapshots` has exactly 1 active row, zero CHECK constraints reference `supervisor`, `authenticated` has column-only `UPDATE` on `app.ai_action_approvals`, `anon`/`authenticated` have zero grants on `department_mailbox_*`, and two concurrent `work_orders` inserts sharing an `incident_id` raise unique violation on `uq_work_order_active_incident`.
3. **Preserve 3-role architecture strictly:** `citizen`, `officer`, `admin` (NO `supervisor` role anywhere).
4. **Rehearse Steps A+B on an isolated local PostgreSQL database** (with two concurrent connections for duplicate-order & RLS checks) before touching staging/hosted.
5. **Reconcile `backend/requirements.lock`:** add pinned `twilio==9.14.1` and its missing transitives (`aiohttp==3.14.5`, `aiohttp-retry==2.9.1`, `requests==2.34.2`, etc.) without churning existing pinned packages.

## 3. Canonical A ↔ B Contract Mapping (No Silent Enum Equivalence)

Implemented in `backend/app/features/work_orders/policy_incident_adapter.py`:

| Domain | Dev A (Authoritative Source) | Dev B (Operational Runtime) | Rule |
| --- | --- | --- | --- |
| Policy outcome | `decision_status = "RESOLVED"` | `outcome = "AUTHORIZED"` | **`RESOLVED` means policy evaluation succeeded — NEVER grievance closure.** |
| Policy outcome | `"INVALID_CATEGORY"` | `"DENIED"` | Fails closed. |
| Policy outcome | `"OUT_OF_SCOPE"` | `"OUT_OF_SCOPE_REFERRAL"` | Out-of-scope taluka referral. |
| Policy outcome | `"NEEDS_CLARIFICATION"` | `"NEEDS_CLARIFICATION"` | Clarification required before routing. |
| Incident link | `"CONFIRMED_SHARED"` | `"CONFIRMED_SHARED_DEFECT"` | Eligible for single shared physical work order (`incident:<id>`). |
| Incident link | `"REVIEW_AMBIGUOUS"` | `"AMBIGUOUS_REVIEW"` | **Kept separate** (`SEPARATE_ORDER_REQUIRED`). |
| Incident link | `"DEPENDENCY"` | `"DEPENDENCY_LINK"` | **Kept separate** (`SEPARATE_ORDER_REQUIRED`). |
| Incident link | `"SEPARATE"` | `"SEPARATE"` | **Kept separate** (`SEPARATE_ORDER_REQUIRED`). |
| Unknown enum | any other value | raises `ValueError` | No implicit fallback. |

## 4. Runtime Callsites Wired in This Integration

- `backend/app/features/work_orders/policy_incident_adapter.py` — single canonical A→B adapter, fresh active DB policy pointer verification, server-controlled lab mode helper, incident execution & fanout bridge, policy activation impact bridge, and clock/roster/proof bridge.
- `backend/app/features/contractor_automation/transports.py` (`queue_meta_whatsapp`) — uses `resolve_server_lab_mock_mode(settings)` and `verify_policy_version_against_active_pointer(conn, expected_policy_version=...)` against fresh `app.policy_snapshots WHERE is_active = true` (never self-compares caller string).
- `backend/app/features/contractor_automation/service.py` — officer-initiated `_send_whatsapp` callsites (`create_contractor_assignment` line 874, `reassign_contractor` line 1561, `verify_completion_evidence` line 2088) now pass `approved_by_user_id=actor.user_id`; citizen milestone callsite (`_dispatch_citizen_stage_notifications` line 295) passes through `queue_meta_whatsapp`'s fresh DB policy check.
- `backend/app/features/whatsapp/repository.py` (`dispatch_queued_whatsapp_outbox`) — blocks outbound HTTP when `resolve_server_lab_mock_mode(settings)` is true and rechecks active DB policy snapshot pointer in Phase A before claiming/sending (releases budget reservation on block).

## 5. Unresolved Dependencies for Dev C & Live Verification

- **Dev C (UI / Manager / 3D / Live Office — untouched here):**
  - Read real persisted `SanitizedEventEnvelope`, `PolicyActivatedEvent`, `EscalationEvent`, and `app.contractor_communication_logs` (including `lab_mock` / `SKIPPED_SANDBOX_POLICY` / `STALE_POLICY_VERSION` / `ACTIVE_POLICY_SNAPSHOT_MISSING`).
  - Keep strict 3-role scoping (`citizen | officer | admin`); never display fabricated ETA, consent, or proof state.
- **Pending Live / Isolated-SQL Verification (NOT claimed complete):**
  - Real PostgreSQL two-connection RLS/concurrency rehearsal of the combined proposed migration sequence.
  - Persisted `app.whatsapp_dispatches.policy_version` column check in the outbox worker send gate.
  - Dedicated voice consent storage and server-side confirmation waiver policy rule.
  - End-to-end live grouped incident case across Citizen, Officer, and Admin portals with real providers.
