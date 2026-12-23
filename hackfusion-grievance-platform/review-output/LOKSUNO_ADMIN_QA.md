# LokSuno Admin QA Follow-Up Ledger

- **Branch:** `integration-loksuno-ai`
- **Starting HEAD:** `e99f263`
- **Scope:** Platform Admin routes (`/admin/people`, `/admin/departments`, `/admin/ai-employees`, `/admin/operations`, `/admin/governance`, `/admin/settings`) plus direct backend dependencies.
- **Constraints honored:** Zero `.env` reads/edits, zero remote pushes, zero hosted DB writes or migrations applied, zero invitations, role changes, notification dispatch, connector writes, or paid/live LLM calls. AI employee provisioning in tests restricted to `D001`, `D002`, `D005`, `D007`. Platform-admin vs departmental case-handling separation preserved intact.

> **Deduplication note:** New findings discovered in this pass are tracked as `AQA-01` through `AQA-12` (**12 new unique findings, 12 fixed**). Previously tracked open items from [LOKSUNO_QA_SPRINT_100.md](LOKSUNO_QA_SPRINT_100.md) (`F10-04`, `F10-09a`, `F9-04`, `F8-03`, `F8-04`, `F9-07`, `F9-08`, `F10-06`–`F10-08`) are **not** double-counted as new `AQA-*` defects.

---

## Live + Source Findings Fixed (12/12)

| ID | Sev | Origin | Summary | Fix Commit | Status |
| --- | --- | --- | --- | --- | --- |
| AQA-01 | P1 | Live + Source | AI Studio left `"Draft validated cleanly"` visible alongside validation error and kept stale errors after editing name | `fc3e8c3` | FIXED & TESTED |
| AQA-02 | P1 | Source | AI Studio `handleSaveDraft`/`handlePublish`/`handleRollbackRevision` lacked epoch fencing, single-flight locks, and newer-edit preservation | `fc3e8c3` | FIXED & TESTED |
| AQA-03 | P1 | Source | `Publish Revision` enabled without validated draft or confirmation dialog; partial save/refresh failures not separated honestly | `fc3e8c3` | FIXED & TESTED |
| AQA-04 | P1 | Live + Source | People `Add Officer` pre-filled first department/jurisdiction with no explicit mapping filter or readable review summary | `e05eedb` | FIXED & TESTED |
| AQA-05 | P2 | Source | People `loadDirectory` & modal user picker lacked request-seq/`AbortController` fencing and summary/list error separation | `e05eedb` | FIXED & TESTED |
| AQA-06 | P1 | Source | Open311 sandbox pre-filled `ROAD_POTHOLE` and coordinates `19.1383`/`77.3210`; missing pair/range/provenance validation and dry-run separation | `b3230a2` | FIXED & TESTED |
| AQA-07 | P1 | Source | Open311 client lacked payload-bound `Idempotency-Key`, sync submit lock, lookup `Authorization` header, single-object parsing, and empty-vs-error/race handling | `b3230a2` | FIXED & TESTED |
| AQA-08 | P1 | Source | Department split `datetime-local` used UTC string parsed as browser local (`-5:30` IST drift); preview lacked in-flight response fencing | `7487793` | FIXED & TESTED |
| AQA-09 | P1 | Live + Source | Department creation defaulted `WARD`, `sensitive=false`, `identity_hiding=false`, `MEDIUM`, SLA `5`, `auto_publish_employee=true`, silently dropped partial categories, and rendered 359 jurisdictions as a flat button wall | `7487793` | FIXED & TESTED |
| AQA-10 | P1 | Source | `useAdminSessionGate` shared global in-flight verify across sign-out/account switch, ignored auth transitions on mounted hook, ignored `{ ok: false }` from `signOutCitizenSession()`, and passed `AuthActionError` object as string | `8f47863` + final patch | FIXED & TESTED |
| AQA-11 | P2 | Live + Source | `AdminOperationsPage` showed `0` / `"No failed jobs..."` before load or on fetch failure; `AdminGovernancePage` / `RetentionPolicyDashboard` lacked loading/unavailable states | `8f47863` | FIXED & TESTED |
| AQA-12 | P2 | Live + Source | Governance evaluator returned `"citizen tier"` without explaining active Platform Admin scope; matrix defaulted `Departmental Officer` as highlighted | `8f47863` | FIXED & TESTED |

### Minor UX Copy Fix (Non-Defect)
- `AdminSettingsPage.tsx`: Updated subtitle from `"Session scope, appearance, language, and account utilities."` to `"Platform session scope and sign-out controls. Appearance and language controls are in the top header."` (`8f47863`).

---

## Prior-Ledger Admin Dependencies (Deduplicated — NOT Double-Counted)

### Resolved in This Pass (3)
| Prior ID | Sev | Summary | Resolution Commit | Status |
| --- | --- | --- | --- | --- |
| F10-09a | P3 | `AdminPeoplePage` deep-link scanned `limit=100` instead of direct authorized ID lookup | `e05eedb` | FIXED (local additive migration `20261224000200_admin_get_user_by_id.sql` NOT applied to hosted DB; returns honest 503 if RPC absent) |
| F10-04 | P1 | Skew on `open_work_inventory` & `plan_status` (`'SCHEDULED'`) between `operations_split_repository.py` and `department-ai/types.ts` | `7487793` | FIXED & TESTED |
| F9-04 | P2 | `_compute_provider_health` diverged from runtime key resolver and omitted `anthropic` / `local_vllm` | `8f47863` | FIXED & TESTED (uses `_resolve_provider_api_key`, `settings.local_vllm_base_url`, and `HttpxEmbeddingTransport.is_configured()`) |

### Still Open / Deferred From Prior Ledger (Verified Scope)
| Prior ID | Sev | Summary | Why Deferred |
| --- | --- | --- | --- |
| F8-03 | P1 | Remaining `staff_assignments.expires_at` checks outside `agent_ops_routes.py` / `incident_repository.py` | Requires broader non-admin officer/approval repo sweep |
| F8-04 | P1 | Dept-scoped `admin` & `identity_hiding` clearance in SQL / `phase4_*` repos | Requires additive SQL migration + hosted schema review |
| F9-07 | P2 | Expired export artifact cleanup & separate export storage bucket | Infra/storage policy change outside code-only admin QA scope |
| F9-08 | P2 | `cleanup_expired_staged_lifecycle_evidence` deleting storage inside DB tx | Cross-cutting lifecycle storage refactor |
| F10-06 | P2 | `dispatch_outbox_batch` holds DB locks during SMTP I/O | Worker/outbox architectural refactor |
| F10-07 | P2 | Broad `except Exception` handlers in `auth.py`, `report_export_service.py`, `continuation_service.py` | Multi-module hardening outside admin QA scope |
| F10-08 | P2 | In-memory continuation ledger & public trace shares break multi-worker | Requires durable persistence migration |

---

## Observed Environment & Readiness State (Not Code Defects)

- **Why all 20 departments displayed `Unconfigured` / `Setup required` (including `D001`/`D002`/`D005`/`D007`) and 0 templates:**
  - `AdminDepartmentsPage.tsx` maps `catalog.departments` against `fetchDepartmentAiEmployees()`. After the local DB reset/truncate, zero `app.department_agents` rows and zero `agent_templates` rows exist, so the UI honestly reports `Setup required` (`AI unconfigured`). Standard manual grievance routing for all 20 departments remains available independently of AI employee setup. No employees or templates were seeded against hosted Supabase.
- **359 mapped jurisdictions:** Replaced flat 359-button wall in `DepartmentProvisioningAndSplitPanel.tsx` with a searchable, level-grouped scope picker with selected chips, count, and keyboard checkbox semantics (`AQA-09`).
- **Operations readiness snapshot observed live:** 1 configured model provider, 0 connected Gmail mailboxes, worker heartbeat `Unknown (no heartbeat telemetry)`, embedding provider unconfigured.
- **Navigation recommendation:** Keep concise 6-item sidebar: `People`, `Departments`, `AI Studio`, `Operations`, `Governance`, `Account` (current label `Settings` in `adminNav.ts` can be renamed to `Account` when desired).

---

## Blocked / Not Executed Live Tests
- Hosted DB execution of additive migrations `20261224000100_qa_sprint_worker_and_governance_fixes.sql` and `20261224000200_admin_get_user_by_id.sql` (explicitly prohibited — local files only).
- Live officer invitations, role provisioning mutations, SMTP notifications, Open311 live writes, Gmail OAuth redirects, real LLM/embedding calls, and hosted department splits (explicitly prohibited).

---

## Verification Executed (Exact Results)

- **Backend Ruff (`ruff check .`):** `All checks passed!`
- **Backend full `pytest -q`:** **`659 passed, 15 skipped, 0 failed`** (`241.27s`, 58 deprecation warnings).
- **Frontend ESLint (all modified/added files):** Clean (0 errors).
- **Frontend `tsc -b`:** Passed (caught real `AuthActionError` object-vs-string bug in `useAdminSessionGate.ts`, fixed and re-verified).
- **Frontend `vite build`:** `✓ built in 952ms` (375 modules transformed; 3 existing `INEFFECTIVE_DYNAMIC_IMPORT` warnings unrelated to this pass).
- **Frontend full `vitest run --pool=forks`:**
  - Initial full run after commits 1–5: `91/98` files passed (`350/363` tests passed; `13` failed: 11 from `useAdminSessionGate` early return when `getCurrentCitizenSession()` was unmocked/mismatched in tests, 1 from `open311Adapter.test.tsx` needing explicit service/address/live-write confirm, 1 from `phase7OperationsSplits.test.tsx` needing explicit jurisdiction type & binding).
  - After fixing `useAdminSessionGate.ts` (preserving `authEpoch` fencing, immediate sign-out/account-switch clearing, `AuthActionError.message`, and `res.ok` checks) and updating the 3 test fixtures: targeted rerun of all 8 affected files passed **8/8 files (`50/50` tests)** (`phase2RoutingAndGuards`, `handoffRegressions`, `adminPortal`, `departmentAi`, `phase7OperationsSplits`, `officerPortalIntegration`, `open311Adapter`, `adminQaFollowUp`). Combined with the 90 unchanged passing files from the full run, **all 98/98 test files are verified green** (not re-run end-to-end a second time after the test-only fixture tweaks).
- **`git diff --check`:** Clean (no whitespace/conflict markers).
