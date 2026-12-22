# D1 Developer Handoff Guide (for D2 & D3)

- **Branch:** `feat/ai-lead` (local only — push when ready for integration)
- **G1 Contract Version:** `1.0.0` (preserved without breaking changes)
- **Owned Scope (D1):** `backend/app/features/department_ai/*` *(EXCEPT D2-owned: `cnn_image_evaluator.py`, `incident_service.py`, `incident_repository.py`)*, `backend/app/jobs/workflow_worker.py`, `backend/scripts/index_historical_grievances.py`, `frontend/src/features/agent-operations/*`, `frontend/src/features/department-ai/AdminAiEmployeesPage.tsx` (playground embed only).
- **D2 Ownership Exceptions inside `department_ai/`:** `cnn_image_evaluator.py`, `incident_service.py`, `incident_repository.py`.

## API Endpoints Added Under `/api/v1`
| Method & Path | Authorization | Notes |
| :--- | :--- | :--- |
| `GET /officer/ai/interventions` | Active staff (`supervisor_svc.get_overview`) | Aggregates approvals, failed/blocked/unavailable items, conflicts |
| `GET /officer/ai/analytics` | Active staff | Real metrics from `queue_health` + work items |
| `GET /officer/ai/traces/sanitized` | Active staff | Strict allowlist preview (`external_publication_enabled: false`) |
| `GET /officer/ai/intelligence` | Active staff | Historical aggregates, `min_cell_threshold >= 3`, limitations disclosed |
| `POST /officer/ai/feedback` | Active staff in target dept (`app.staff_assignments` / `app.is_platform_admin`) | Durable `PostgresAgentFeedbackRepository`; explicit `503` if migration `20261222000100` unapplied |
| `GET /officer/ai/feedback/analytics` | Active staff (dept-scoped when filtered) | Durable `PostgresAgentFeedbackRepository.analytics`; explicit `503` if unmigrated |
| `POST /officer/ai/feedback/{id}/promote` | Authoritative `supervisor`/`admin` in target dept (`app.staff_assignments` / `app.is_platform_admin`) | Durable atomic promotion; plain `officer` rejected with `403`; `503` if unmigrated |
| `GET /admin/department-ai/readiness` | Platform admin | Read-only check comparing official directory vs active/published `app.department_agents` |
| `POST /admin/traces/publish` | Platform admin | Publishes expiring, revocable, B6 allowlist-projected execution trace (refuses sensitive runs) |
| `DELETE /admin/traces/{token}` | Platform admin | Immediately revokes a published execution trace share token |
| `GET /public/execution-trace/{token}` | Public read-only token | Strictly redacted events + `X-Robots-Tag: noindex, nofollow` + `Cache-Control: no-store`; `404` when revoked/expired |
| `POST /admin/ai/knowledge/upload-preview` | Platform admin (`service.list_admin_sources`) | Extracts untrusted text from `.txt`/`.md`/`.csv`/`.pdf` (`pypdf`)/`.docx` (stdlib XML) ≤5 MB; `auto_published: false` |
| `POST /admin/department-ai/playground` | Platform admin | Dry-run sandbox preview (zero side effects) |
| `POST /admin/department-ai/playground/live` | Platform admin | Bounded 2-step `complete_turn()` sandbox with `history.search` read-only tool & simulated write proposals |

## Frontend Exports (`frontend/src/features/agent-operations/index.ts`)
- `AgentOperationsCenterPage` (routed at `/officer/ai/operations` inside `SupervisorRouteGuard`) — unified simultaneous **Investigation Workspace** (Header + Graph Canvas + Contextual Inspector + Compact Replay Bar), Intervention Inbox with `View in workspace` navigation, Readiness, Analytics, District Intelligence, Playground, and Sanitized Trace publication.
- `AiInvestigationPanel` (ready for D3 to mount inside `OfficerCaseWorkspace`)
- `MultiAgentGraphView`, `AgentTimelineAndReplay`, `DistrictIntelligencePanel`, `SafePlaygroundPanel` (already embedded in `AdminAiEmployeesPage`)
- `PublicTraceViewerPage` (routed at `/trace/:shareToken`, unauthenticated read-only)

## Authoritative Event Identity (`app.execution_events`)
- `TriageExecutionEventSummary` now exposes optional `workflow_run_id`, `grievance_id`, and `correlation_id` directly from `app.execution_events` (backward-compatible default `None`).
- `executionState.ts` filters strictly by execution run, deduplicates by `seq_id`, sorts chronologically, and masks future steps as `Pending` during replay.

## Proposed Additive Migration (NOT Applied to Hosted Supabase)
- `supabase/migrations/20261222000100_d1_agent_memory_and_feedback.sql`
  - Tables: `app.agent_memory_records`, `app.agent_feedback_records`, `app.proactive_scan_state` (`FORCE ROW LEVEL SECURITY`).
  - Repositories: `PostgresAgentMemoryRepository`, `PostgresAgentFeedbackRepository`, `PostgresProactiveScanCursorRepository` in `backend/app/features/department_ai/agent_memory_repository.py`.

## Feature Flags (Default Safe/Off)
- `PROACTIVE_MONITORING_ENABLED=false` (opt-in required)
- `PROACTIVE_INTERVAL_SECONDS=<seconds>` (opt-in required)
- `PROACTIVE_MAX_CASES_PER_CYCLE=5`
- `PROACTIVE_SCAN_BATCH_SIZE=100`
- `PROACTIVE_COOLDOWN_SECONDS=900`

## Integration Dependencies for D2 & D3
- **D3:** Mount `<AiInvestigationPanel />` inside `OfficerCaseWorkspace`; confirm authoritative SLA service contract.
- **D2:** Confirm related-incident & cross-service thread signal interfaces to clear `unavailable_signals` in `ProactiveCaseSnapshot`; emit continuation events matching `ContinuationEvent` in `continuation_service.py`.

## Verification Commands
```powershell
# Backend
cd backend
.\.venv\Scripts\python.exe -m ruff check app/features/department_ai/ tests/
.\.venv\Scripts\python.exe -m pytest tests/test_d1_batch_c_final_fixes.py tests/test_d1_batch_c_continuation.py tests/test_d1_batch_c_integration.py tests/test_d1_batch_b_integration.py tests/test_d1_batch_a_integration.py tests/test_department_ai_phase4_delegation_approvals.py -q
.\.venv\Scripts\python.exe scripts/index_historical_grievances.py --department D002 --max-records 10 --dry-run

# Frontend
cd frontend
pnpm exec eslint src/features/agent-operations src/features/department-ai
pnpm exec vitest run src/features/department-ai/departmentAi.test.tsx src/features/agent-operations/AgentOperationsCenter.test.tsx
pnpm build
```

## Known Limitations & Hosted Supabase Snapshot (Read-Only Verified)
- Hosted Supabase has **20** official departments and **4** active, published AI employees (`D001`, `D002`, `D005`, `D007`); 16 departments still require admin configuration/publication.
- Migration `20261222000100_d1_agent_memory_and_feedback.sql` is **NOT yet applied** on hosted Supabase (`app.agent_memory_records`, `app.agent_feedback_records`, `app.proactive_scan_state` do not exist). Feedback routes are wired to `PostgresAgentFeedbackRepository` and return an explicit `HTTP 503` until that migration is applied (no silent in-memory fallback in production).
- Public execution trace shares (`_PUBLISHED_TRACE_SHARES`) are process-local in-memory for single-instance operation.
- Isolated local Postgres execution and authenticated live browser screenshot QA have not been run in this environment (Docker Desktop daemon stopped; no auth bypasses introduced).
- Hosted Supabase was NOT mutated, no `.env` files were modified, and `feat/ai-lead` has NOT been pushed.
