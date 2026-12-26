# A11 / B11 Exact Integration Handoff (`feat/v4-b-sprint`)

> **Classification:** **DEV B COMPLETE (Fixture & Local TestClient Verified)** — NOT yet merged to `master`, NOT deployed, NOT live-verified on isolated PostgreSQL, live Playwright, SMTP/SMS, live multimodal vision, or remote LangSmith.

## 1. Scoped B Routers for Developer A Registration (`backend/app/main.py` under `/api/v1`)
All eight routers fail closed (`401` when auth scope dependency is unregistered, `503` when DB/storage adapter is unregistered) and enforce server-derived identity, role, case scope, epoch/revision, and idempotency.

| Router Module | Prefix | Endpoints | Dependencies A Must Override |
|---|---|---|---|
| `app.features.v4_workspace.router.router` | `/v4/workspace` | `GET /{role}/cases/{case_id}` | `get_workspace_caller_scope`, `get_workspace_data_provider` |
| `app.features.v4_proof.router.router` | `/v4/proof` | `GET /health`, `GET /cases/{case_id}/packages`, `GET /packages/{package_id}/evidence`, `POST /packages/{package_id}/evidence`, `GET /packages/{package_id}/c3`, `POST /evidence/{evidence_id}/signed-link` | `get_proof_caller_scope`, `get_v4_proof_service` |
| `app.features.v4_notices.router.router` | `/v4/notices` | `GET /cases/{case_id}/receipts` | `get_notices_caller_scope`, `get_notices_service` |
| `app.features.v4_consultation.router.router` | `/v4/consultation` | `GET /cases/{case_id}/cycles`, `GET /cycles/{cycle_id}/replies`, `POST /cycles/{cycle_id}/replies` | `get_consultation_caller_scope`, `get_consultation_service` |
| `app.features.v4_coverage.router.router` | `/v4/coverage` | `GET /cycles/{cycle_id}/snapshots`, `GET /cycles/{cycle_id}/latest` | `get_coverage_caller_scope`, `get_coverage_repository` |
| `app.features.v4_review.router.router` | `/v4/review` | `GET /queue`, `GET /cases/{case_id}/entries`, `POST /packets/{packet_id}/decisions` | `get_review_caller_scope`, `get_review_service` |
| `app.features.v4_recurrence.router.router` | `/v4/recurrence` | `GET /cases/{case_id}/watches`, `GET /watches/{watch_id}/candidates` | `get_recurrence_caller_scope`, `get_recurrence_service` |
| `app.features.v4_studio.router.router` | `/v4/studio` | `GET /presets`, `GET /{department_code}/revisions`, `POST /validate`, `POST /simulate`, `POST /publish`, `POST /{department_code}/rollback/{target_revision_id}` | `get_studio_caller_authority`, `get_employee_revision_backend` |

## 2. Security Invariants Enforced Server-Side
- **B02 proof uploads:** `source_role` derived strictly from authenticated `caller.role_scope` (spoofed values and `public_safe` uploads rejected with `HTTP 403`). Early case auth check before reading bytes; 64 KiB chunked streaming capped at 10 MB (`HTTP 413`). Sanitized `ProofEvidencePublicResponse` omits `storage_key`, `scoped_idempotency_key`, `payload_fingerprint`, and raw `actor_id`.
- **B04 notices:** `grievance_id` required explicitly in `PostgresNoticeReceiptRepository.save_receipt` (fails loudly if absent rather than inserting `NULL`). Citizen callers receive only their own `citizen_owner` visibility receipts.
- **B05 consultation:** `owner_user_id` derived strictly from authenticated `caller.actor_id` (absent from request body); only `citizen_owner` may submit replies; epoch/cycle mismatch returns `409`; reply views strip raw `owner_user_id`.
- **B06 coverage & B08 recurrence:** Strictly staff-only (`403` for `citizen_owner`); read-only and candidate-only (zero official status mutation).
- **B07 independent review:** Reviewer ID and role derived strictly from server auth; conflicted prior owners rejected (`403`); full canonical `C5DecisionPacket` persisted in `packet_payload` JSONB (zero hardcoded `rule_id`); duplicate receipt inserts blocked by unique constraint; `STALE` entries never resurrect prior receipts.

## 3. PostgreSQL Adapters & Draft SQLs (Caller-Owned Transactions, Zero `COMMIT`)
All six draft SQL files include `ENABLE`/`FORCE ROW LEVEL SECURITY`, `REVOKE ALL FROM PUBLIC, anon`, department-scoped `authenticated` `SELECT` policies verified against `app.grievances.citizen_user_id`, `app.grievances.department_id`, and `app.staff_assignments.expires_at`, `service_role` policies, FK/lookup indexes, and explicit rollback notes:

1. `docs/v4/B02/draft_migration.sql` → `backend/app/features/v4_proof/postgres_repository.py` (`PostgresProofRepository`)
2. `docs/v4/B04/draft_migration.sql` → `backend/app/features/v4_notices/postgres_repository.py` (`PostgresNoticeReceiptRepository`)
3. `docs/v4/B05/draft_migration.sql` → `backend/app/features/v4_consultation/postgres_repository.py` (`PostgresConsultationRepository`)
4. `docs/v4/B06/draft_migration.sql` → `backend/app/features/v4_coverage/postgres_repository.py` (`PostgresCoverageSnapshotRepository`) — *depends on B05*
5. `docs/v4/B07/draft_migration.sql` → `backend/app/features/v4_review/postgres_repository.py` (`PostgresReviewDeskRepository`)
6. `docs/v4/B08/draft_migration.sql` → `backend/app/features/v4_recurrence/postgres_repository.py` (`PostgresRecurrenceRepository`)

> Developer A owns numbering these SQL drafts under `supabase/migrations/`, updating `docs/v4/migration_manifest.json`, rehearsing against an isolated PostgreSQL instance, and publishing to Supabase after merge.

## 4. Connected Frontend Portals (`frontend/src/features/v4-portals/`)
- `v4ApiClient.ts`: Typed authenticated client for all scoped B routers with explicit error classification (`forbidden`, `stale`, `unavailable`, `too_large`, `invalid`, `failed`), client-side 10 MB upload check, and zero fake fallbacks.
- `V4CaseWorkspaceHost` (mounted with live `nativeLanguage` `'en' | 'hi' | 'mr'`):
  - `frontend/src/features/citizen-portal/GrievanceDetailScreen.tsx` (`serverRole="citizen"`)
  - `frontend/src/features/officer-portal/OfficerCaseWorkspace.tsx` (`serverRole={isSupervisor ? 'supervisor' : 'officer'}`)
  - `frontend/src/features/supervisor-review/SupervisorReviewQueue.tsx` (`serverRole="supervisor"`)
  - Loads real proof items (removed hardcoded `items={[]}`), notices, staff coverage, staff review entries, and staff recurrence watches/candidates. Enables consultation submit (removed hardcoded `disabled`), proof upload, derivative signed-link refresh, and independent review submission strictly from server `capabilities`, refreshing after confirmed writes.
- `V4StudioPolicyAdapter` mounted inside `frontend/src/features/department-ai/AdminAiEmployeesPage.tsx` (`employee` section) wired to `/api/v1/v4/studio/*` with publish disabled whenever backend is unavailable/unauthorized.

## 5. Exact Local Verification Evidence
- `ruff check` on all B modules & tests: **0 errors** (`All checks passed!`).
- `pytest tests/v4/B02..B11` (`PYTHONPATH` = `hackfusion-grievance-platform`): **30 passed, 0 failed**.
- `pytest tests/test_ai_support_resume_contract.py`: **3 passed, 0 failed**.
- `pytest tests/v4/`: **82 passed, 4 failed** (solely A01/A05/A07 missing uncommitted `LokSuno_Contractors_Template.xlsx` and `LokSuno_Contractors_Synthetic.xlsx`).
- `eslint` on `v4-portals`, `GrievanceDetailScreen`, `OfficerCaseWorkspace`, `SupervisorReviewQueue`, `AdminAiEmployeesPage`: **exit 0**.
- `vitest`: **4 files, 16/16 passed** (`v4Harness` 5, `supportResumeContract` 2, `v4Portals` 6, `supervisorReview` 3 including axe check).
- `tsc -b --noEmit && vite build`: **exit 0** (404 modules transformed, `built in 3.97s`).

## 6. Joint Release Blockers Remaining (Outside B Scope)
1. **Isolated PostgreSQL rehearsal:** Unavailable in this environment (Docker Desktop daemon not running; no local `psql`/`postgres` binary). A must rehearse B02, B04–B08 SQL + RLS after numbering.
2. **A `main.py` router & dependency registration** for all 8 B routers above using canonical DB/Storage/Auth dependencies.
3. **Missing uncommitted `.xlsx` workbooks** (`LokSuno_Contractors_Template.xlsx`, `LokSuno_Contractors_Synthetic.xlsx`) causing the 4 A01/A05/A07 failures on clean checkouts.
4. **Live external integrations:** Multimodal vision backend (returns explicit `unavailable`), SMTP/SMS credentials, remote LangSmith trace URL (`G18`), and live Playwright cross-role E2E after joining A11 + B11 on one SHA.
