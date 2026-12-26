# A11 / B11 Exact Integration Handoff (`feat/v4-b-sprint`)

> **Classification:** Code & contract verified locally against test doubles + FastAPI `TestClient` + parameterized `psycopg` SQL adapters. **NOT pushed, NOT merged to `master`, NOT live-deployed.**

## 1. Security Fix Delivered for Independent QA Finding
- **Issue reproduced by QA:** Caller with `role_scope=citizen_owner` submitted `source_role=officer` and received `HTTP 201, FINALIZED, source_role=officer`.
- **Fix applied in `backend/app/features/v4_proof/{router,service,schemas}.py`:**
  - `source_role` is derived strictly from server-verified `caller.role_scope` (`_SCOPE_TO_SOURCE_ROLE`). Any client-supplied mismatch or `public_safe` upload is rejected with `HTTP 403`.
  - Direct service calls accept `caller_role_scope` and enforce identical rejection.
  - Multipart upload is streamed in 64 KiB chunks (`_read_bounded_upload`) and aborts with `HTTP 413` before unbounded buffering.
  - API responses use sanitized `ProofEvidencePublicResponse` omitting `storage_key`, `scoped_idempotency_key`, `payload_fingerprint`, and raw `actor_id`.
- **Verified negative cases (`backend/tests/v4/B02/test_b02_private_proof_intake.py`):** Spoofed `officer`/`contractor_email`/`supervisor`/`field_inspector` (`403`), `public_safe` upload (`403`), wrong case (`403`), oversized upload (`413`), sanitized DTO check, cross-case idempotency isolation, `DIGEST_MISMATCH` replay, concurrent retries, equal-name/equal-length email attachments, corrupt/truncated PNG quarantine, real JPEG EXIF stripping + derivative-only signed URLs.

## 2. Exact Developer A Router & Dependency Wiring (`backend/app/main.py`)
Register these three B-owned routers under `/api/v1`:
1. **`app.features.v4_proof.router.router`** (`/v4/proof/...`)
   - Override `get_v4_proof_service` → `PrivateProofIntakeService(storage=PrivateStorageAdapter, repository=PostgresProofRepository(conn))`
   - Override `get_proof_caller_scope` → DB-derived `ProofCallerScope(actor_id, role_scope, authorized_case_ids)`
2. **`app.features.v4_studio.router.router`** (`/v4/studio/...`)
   - Override `get_employee_revision_backend` → adapter wrapping existing `app.features.department_ai.repository` / `operations_service`
   - Override `get_studio_caller_authority` → DB-derived `StudioCallerAuthority(actor_id, role, allowed_department_codes)`
3. **`app.features.v4_workspace.router.router`** (`/v4/workspace/{role}/cases/{case_id}`)
   - Override `get_workspace_caller_scope` → DB-derived `WorkspaceCallerScope(actor_id, verified_role, authorized_case_ids)`
   - Override `get_workspace_data_provider` → canonical DB provider joining case, proof, consultation, review, and action records

## 3. Real PostgreSQL Repository Adapters (Caller-Managed Transactions, No Internal Commits)
- `backend/app/features/v4_proof/postgres_repository.py` → `PostgresProofRepository` (`docs/v4/B02/draft_migration.sql`)
- `backend/app/features/v4_notices/postgres_repository.py` → `PostgresNoticeReceiptRepository` (`docs/v4/B04/draft_migration.sql`)
- `backend/app/features/v4_consultation/postgres_repository.py` → `PostgresConsultationRepository` (`docs/v4/B05/draft_migration.sql`)
- `backend/app/features/v4_review/postgres_repository.py` → `PostgresReviewDeskRepository` (`docs/v4/B07/draft_migration.sql`)
- `backend/app/features/v4_recurrence/postgres_repository.py` → `PostgresRecurrenceRepository` (`docs/v4/B08/draft_migration.sql`)
- Draft SQL awaiting A migration numbering & RLS tests: `docs/v4/B02`, `B04`, `B05`, `B06`, `B07`, `B08`.

## 4. Portal Integration Status
- `V4CaseWorkspaceHost` (`frontend/src/features/v4-portals/`) is wired directly into existing `GrievanceDetailScreen.tsx` and `OfficerCaseWorkspace.tsx` using real authenticated session identity — zero duplicate portal shell, zero role toggles, zero `LS-SIM-*` fixtures. Renders honest `unavailable` until A registers `/api/v1/v4/workspace/{role}/cases/{case_id}`.
- Existing `AdminAiEmployeesPage.tsx` remains the authoritative Studio UI; `v4_studio.router` delegates to existing `department_ai` employee revision APIs.

## 5. Remaining Blockers Before Joint Release Sign-Off
1. Developer A migration numbering & publication of `docs/v4/B02..B08/draft_migration.sql` + isolated PostgreSQL RLS verification.
2. Live `main.py` registration of the 3 B routers and canonical DB/Storage adapters.
3. Missing uncommitted `.xlsx` workbooks (`LokSuno_Contractors_Template.xlsx`, `LokSuno_Contractors_Synthetic.xlsx`) causing 4 A01/A05/A07 test failures on clean worktrees.
4. Live multimodal vision backend (currently returns explicit `unavailable`), SMTP/SMS credentials, and remote LangSmith public synthetic trace link (`G18`).
5. Isolated Postgres + Playwright cross-role browser verification after A11 + B11 join on one pinned integration SHA.
