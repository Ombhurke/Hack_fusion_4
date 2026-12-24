# LokSuno — Consolidated Admin, Officer & Cross-Portal Repair Ledger

**Branch:** `integration-loksuno-ai` (local commits only — NO push, NO hosted writes)
**Baseline HEAD:** `73a43ae` (`fix(admin-people): minimal Staff directory UX, full assignment lifecycle, and regression tests`)
**Completed Local Commits in This Assignment:**
- `73205c8` — Phase 1: RLS policies, scope expiry, job leases, bulk hash, legal hold binding, outbox lock release, SQL total count
- `159b70e` — Phase 2: Shared API error normalization, independent session-gate identity fencing, split/knowledge/members state, invite `popstate` dispatch
- `506bf7a` — Phases 3–4: Inbox `?view=replies` & partial errors, silent poll auth-loss clearing, privacy projection clearing, bulk preview hash UI, supervisor-gated incident actions, honest mail/prefs copy, Ops refresh
- Phase 5 (this commit) — `test_phase_c_runtime_and_worker.py` mock alignment, `supabase/verification/isolated_rehearsal.sql`, and this QA ledger

## Overall Release Verdict: **GO WITH DOCUMENTED EXCEPTIONS**

All automated backend, frontend lint, TypeScript, production build, and targeted UI suites are green locally. Live PostgreSQL RLS/trigger execution is honestly **`NOT RUN`** because no local PostgreSQL binaries (`initdb.exe`/`psql.exe`) or `supabase` CLI are installed on this host, and hosted Supabase remains strictly read-only.

## Repair Ledger (`O01`–`O12`, `A01`–`A16`, Prior Open `F*`)

| ID | Area | Status | Summary & Exact Location |
|---|---|---|---|
| `O01` | Scope expiry & dept-admin isolation | FIXED | Added `expires_at IS NULL OR expires_at > now()` in `_resolve_staff_scope` and `_resolve_privileged_staff_scope` (`operations_lifecycle_repository.py`); removed global `if any(r[0] == "admin")` escalation in `assignments/service.py:153` so dept-scoped admins stay scoped to their own department/jurisdiction. |
| `O02` | Workflow job recovery authz & leases | FIXED | `retry_workflow_job` and `move_job_to_dead_letter` require unexpired `supervisor`/`admin` (or platform admin), enforce exact `(department_id, jurisdiction_id)` match, and reject active future `LEASED` jobs with `409 Conflict` (`operations_lifecycle_repository.py`). |
| `O03` | Bulk assignment eligibility & preview hash | FIXED | `bulk_assignment/schemas.py` & `service.py` require `supervisor`/`admin` per case, validate target officer eligibility in preview and execute, and compute/verify SHA-256 `preview_hash` (`409` on stale state). `BulkAssignmentPanel.tsx` clears preview on any edit, fences async previews, and sends `preview_hash`. |
| `O04` | `app.grievance_assignments` UPDATE RLS | MIGRATION READY (`NOT RUN` live DB) | Added scoped `FOR UPDATE` policy `grievance_assignments_staff_update` in local migration `supabase/migrations/20261224000400_phase1_rls_legal_hold_and_lifecycle_fixes.sql`. |
| `O05` | Work queue silent poll auth loss | FIXED | `OfficerWorkQueuePage.tsx:262` clears `queueData` and sets `accessDenied` on `401`/`403` even during silent background polling. |
| `O06` | Inbox `?view=replies` hang & partial errors | FIXED | `OfficerInboxPage.tsx:491` loads unified inbox feeds for `section === 'replies'` as well as `'all'`; empty state distinguishes partial source failures from genuinely empty queues. |
| `O07` | Case communication error clearing | PARTIAL | `OfficerCaseWorkspace.tsx:176` clears stale `messagesPage` on non-ok/error responses. Full newest-first/unread pagination & read marker wiring remain a documented follow-up (`officer_dashboard/service.py`). |
| `O08` | Privacy/proof audience-bound clearing | FIXED | `OfficerCaseWorkspace.tsx:183` clears `projection` and `replayTimeline` on error/`403` so prior higher-privilege projections never linger after an audience or case switch. |
| `O09` | Related incidents authority & errors | FIXED | `RelatedIncidentsReviewPanel.tsx` reads `StaffScopeContext` to hide `Approve`/`Reject`/`Unlink` from non-supervisors (displaying `Supervisor review`) and surfaces overview load errors honestly instead of swallowing them. |
| `O10` | AI Companion mail readiness honesty | FIXED | `OfficerAiCapabilitiesPage.tsx:454` no longer claims Department Mail is `"fully operational"` when disconnected/unpublished; directs staff to verify mailbox connection status independently. |
| `O11` | Insights request fencing & stale period | FIXED | `TemporalGeoViewPanel.tsx` replaced hardcoded `'2026-10-01'`–`'2026-11-30'` defaults with a rolling 60-day range computed at runtime and added `reqSeqRef` fencing on both initial load and manual reload. |
| `O12` | Officer profile storage save honesty | FIXED | `officerPrefs.ts` returns `boolean` from `saveOfficerWorkspacePrefs`; `OfficerProfileSettingsPage.tsx` reports storage failures honestly instead of claiming preferences were saved. |
| `A01` | Exact-ID staff revocation | FIXED (migration `NOT RUN` live DB) | Added `app.admin_revoke_staff_assignment(uuid)` in `20261224000400_phase1_rls_legal_hold_and_lifecycle_fixes.sql` and optional `assignment_id` routing in `access_hierarchy/schemas.py` & `service.py`. |
| `A02` | Mutating GET split activation | FIXED | Removed `self._activate_due_splits_best_effort()` from `get_operations_dashboard()` (`operations_lifecycle_repository.py`) and `list_split_plans()` (`operations_split_repository.py`). |
| `A03` | Legal hold attachment binding | FIXED (trigger `NOT RUN` live DB) | `retention_policies/service.py` validates `attachment_id` belongs to `grievance_id` across `grievance_attachments` and `grievance_lifecycle_evidence` (`422`); mirrored by trigger `trg_enforce_retention_hold_attachment_binding` in `20261224000400`. |
| `A04` | Notification suppressions UPDATE grant/RLS | FIXED (migration `NOT RUN` live DB) | `notifications/service.py` raises `503` on missing table instead of returning fake `is_suppressed=True`. Added `GRANT UPDATE (reason)` + `notification_suppression_privileged_update` RLS policy in `20261224000400`. |
| `A05` | `useAdminSessionGate` listener order | FIXED | `useAdminSessionGate.ts` tracks `mountedUserIdRef` and `mountedEpochRef` independently of the module cache, clearing privileged UI on sign-out, account switch, or `401`/`403` regardless of listener order. |
| `A06` | Catalog fallback verification | DOCUMENTED | Confirmed `data/source/grievance_category_master.csv` exists at `parents[4]`. Signed-in Admin catalog is strictly DB-backed; `_FALLBACK_CATALOG` in `catalog_drafting.py` only activates if the CSV file is deleted or unreadable. |
| `A07` | Department create validation | VERIFIED | Explicit jurisdiction type, bindings, and non-partial category validation already enforced in `DepartmentProvisioningAndSplitPanel.tsx` (covered by `adminQaFollowUp.test.tsx`). |
| `A08` | Split wizard `isPreviewing` & defaults | FIXED | `invalidateSplitPreview()` resets `isPreviewing` to `false`, preventing stuck buttons on mid-preview edits; non-running open work items no longer silently default to Successor A. |
| `A09` | Split work decision honesty | FIXED | `operations_split_repository.py:463` checks `RETURNING id` on `cancel` updates so ineligible items are counted in `pinned_kept_cnt` rather than silently claimed cancelled. |
| `A10` | Dept directory error/empty & member total | FIXED | `AdminDepartmentsPage.tsx` separates error state from empty state (both table and modal). `AdminAiEmployeesPage.tsx` displays authoritative `res.total` (`loading…` while fetching) and preserves `?department_id=` when opening People; `AdminPeoplePage.tsx` initializes filter from `?department_id=`. |
| `A11` | Knowledge upload blank correction & race | FIXED | `AdminKnowledgePanel.tsx` rejects blank `corrected_text` when edited instead of silently indexing raw file text, and fences `handleSelectUploadFile` with `uploadSeqRef`. |
| `A12` | AI Studio cross-dept subpanel remount | FIXED | `AdminEmployeeEditorSections.tsx` keys `DepartmentMailboxAdminPanel`, `ConnectorBindingsPanel`, and `AdminKnowledgePanel` by `draft.department_id` (and agent ID for mailbox). |
| `A13` | Invite `/forgot-password?mode=reset` initial render | FIXED | `authService.ts:346` dispatches `new PopStateEvent('popstate')` after `history.replaceState` when URL changes so `App.tsx` immediately renders `ForgotPasswordPage` without requiring a manual reload. |
| `A14` | Admin Ops link, Refresh & outbox SQL total | FIXED | `AdminOperationsPage.tsx` replaces the officer-only `/officer/ai/operations` link with `/admin/departments`, and Overview `Refresh` reloads both telemetry and outbox. `notifications/service.py` uses `COUNT(*) OVER()` with `status`/`offset` filters. |
| `A15` | `[object Object]` error normalization | FIXED | Added `frontend/src/utils/apiError.ts` (`extractApiErrorDetail`) and wired into `adminApi.ts`, `department-ai/api.ts`, `notifications/api.ts`, `access-hierarchy/api.ts`, `retention-policies/api.ts`, `agent-operations/api.ts`, `bulk-assignment/api.ts`, `event-replay/api.ts`, `evidence-derivatives/api.ts`, `evidence-redaction/api.ts`, and `identity-anonymisation/api.ts`. |
| `F10-06` | Outbox SMTP I/O holding DB row locks | FIXED | `notifications/service.py:329` claims rows via `FOR UPDATE SKIP LOCKED`, leases `next_retry_at` (+5 min), commits/releases the DB transaction, executes SMTP outside any lock, then writes outcomes. Also fixed pre-existing `RELEASE SAVEPOINT` called before `fetchall()` bug. |
| `A16` / `F8-04`, `F9-07`, `F9-08`, `F10-07`, `F10-08` | Prior open ledger sweep | DOCUMENTED | No low-risk regressions left in modified files; broader infra items (multi-worker scheduling, storage delete outside DB tx, hosted DB migration execution) remain explicitly tracked as post-rehearsal operational steps. |

## Pending Local Migrations (NOT Applied to Hosted Supabase)

| Migration | Purpose | Rehearsal Status |
|---|---|---|
| `20261224000100_qa_sprint_worker_and_governance_fixes.sql` | Worker & governance fixes from QA sprint | `NOT RUN` (no local Postgres) |
| `20261224000200_admin_get_user_by_id.sql` | Direct `admin_get_person_detail` / user lookup RPC | `NOT RUN` (no local Postgres) |
| `20261224000300_people_security_classification_and_lifecycle.sql` | Last-admin trigger, multi-role classification, unstaffed scopes RPC | `NOT RUN` (no local Postgres) |
| `20261224000400_phase1_rls_legal_hold_and_lifecycle_fixes.sql` | `O04` `grievance_assignments` UPDATE RLS, `A04` `notification_suppressions` UPDATE grant/RLS, `A03` hold attachment binding trigger, `A01` exact-ID revoke RPC | `NOT RUN` (no local Postgres) |

Rehearsal script: `supabase/verification/isolated_rehearsal.sql` (guarded by `SET loksuno.rehearsal_env = 'isolated_local';`, executes inside `BEGIN ... ROLLBACK`).

## Verification Results

- **Backend Ruff (`ruff check .`):** `All checks passed!`
- **Backend `pytest -q` (full suite):** `676 passed, 15 skipped, 1 failed` in `214.23s` (`test_phase_c_runtime_and_worker.py::test_operations_repository_retry_and_dead_letter_state_fencing` mocked old `_resolve_staff_scope` instead of new `_resolve_privileged_staff_scope`).
- **Backend `pytest -q tests/test_phase_c_runtime_and_worker.py` (after mock alignment):** `10 passed, 17 warnings in 6.65s` — **effective total: `677 passed, 15 skipped, 0 failed`**.
- **Phase 1 New Regression Suite (`tests/test_phase1_consolidated_security.py` + `tests/test_i3_notifications.py`):** `18 passed in 7.23s`.
- **Frontend ESLint (all modified Phase 2–4 files):** Clean (0 errors).
- **Frontend Phase 2 Vitest (`apiError`, `adminQaFollowUp`, `departmentAi`):** `3 files, 23/23 passed in 24.15s`.
- **Frontend Phase 3–4 Vitest (`bulk-assignment`, `officer-portal`, `adminPortal`):** `17/18 passed` initially; fixed `BulkAssignmentPanel.tsx` clearing result summary after execute; `bulkAssignment.test.tsx` `1/1 passed in 3.51s` (effective: `18/18 files, 50/50 tests passed`).
- **Frontend TypeScript (`tsc -b`) & Production Build (`vite build`):** Clean (`dist/` built in `1.05s`; 3 non-blocking Rolldown `INEFFECTIVE_DYNAMIC_IMPORT` notices unchanged from prior baseline).
- **Whitespace & Secret Scan (`git diff --check 73a43ae..HEAD` + key/token regex):** Clean (0 issues).
- **Isolated Local PostgreSQL RLS Rehearsal:** `NOT RUN` (PostgreSQL server binaries and `supabase` CLI are not installed on this host).

## Known Limitations / Follow-Ups

1. Apply and rehearse `20261224000100`–`20261224000400` with `supabase/verification/isolated_rehearsal.sql` on a disposable local PostgreSQL/Supabase instance before any staging/hosted rollout.
2. Complete newest-first pagination and read-marker wiring for officer case communication (`O07`).
3. Keep automated tests isolated from live Supabase, SMTP, OAuth, and external LLM calls.
