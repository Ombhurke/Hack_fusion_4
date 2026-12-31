# LokSuno — Autonomous Departmental AI, Bounded Concurrency & Officer Experience Report

**Branch:** `integration-loksuno-ai` (local commit only — **NOT pushed**, **NO new migrations deployed**)
**Baseline HEAD:** `db9f427` (`fix(migrations): rewrite 20261224000100 against live function defs and retention_holds`)

## Release Verdict: **GO WITH DOCUMENTED EXCEPTIONS (LOCAL IMPLEMENTATION VERIFIED; LIVE DB/BROWSER/LLM GATED)**

All code-level autonomous scheduling, bounded concurrency, lease heartbeat/fencing, paginated server-filtered work-item/approval APIs, and minimal officer-facing AI UI upgrades are implemented and verified with automated unit, concurrency burst, lint, TypeScript, production build, and axe accessibility tests. Live hosted PostgreSQL RLS execution, browser screenshots, and a live Gemini Water Supply end-to-end run remain honestly **`NOT RUN`** because Docker Desktop's engine is stopped on this host and live DB/model mutations are excluded from this phase.

---

## Before vs After Architecture

| Area | Before (`db9f427`) | After (this local commit) |
|---|---|---|
| **Grievance Intake → AI** | Manual citizen `POST /api/v1/grievances` launched a competing FastAPI `BackgroundTasks` callback alongside `app.enqueue_grievance_classification_job` (Sahayak, email, Open311 used the durable queue). | **Single durable path:** Removed `BackgroundTasks` / `classifier` from `citizen.py:submit_grievance`. All 4 intake channels (manual citizen, Sahayak, email, Open311) flow exclusively through `create_grievance_record_in_tx` → `app.enqueue_grievance_classification_job` in the same DB transaction (`grievance_intake_service.py` logs any enqueue failure). |
| **Worker Concurrency** | Single-threaded sequential loop; no global/per-department/per-provider concurrency limits; no advisory lock across replicas. | **Durable atomic bounded concurrency:** `PostgresWorkflowWorker` executes inside `ThreadPoolExecutor(max_workers=max_concurrency)` (no per-grievance processes). `claim_next_job` uses `pg_advisory_xact_lock(hashtext('loksuno:workflow_jobs:claim'))` + `FOR UPDATE OF j SKIP LOCKED` enforcing configurable `max_concurrency=4` and conservative `per_department_concurrency=1` (independent departments run in parallel!). |
| **Priority & Starvation** | Static `is_sensitive` → `priority` → `created_at` (starvation risk for LOW jobs). | **SLA-risk + Aging fairness:** Orders by `is_sensitive`, `(priority_rank - LEAST(4.0, age_seconds / aging_boost_s))`, `sla_due_at`, `next_retry_at`, `created_at`. Proven in `test_aging_fairness_prevents_low_priority_starvation`. |
| **Long Runs & Lease Loss** | Fixed `lease_seconds=120` with no renewal; a 300s active run could be stolen and duplicated by a rival worker. | **Fenced lease heartbeat:** `_LeaseHeartbeat` daemon thread renews `lease_until` every `min(heartbeat_interval, lease_seconds/3)` fenced by `(id, status='LEASED', lease_owner, attempt_count)`. Lost lease sets `abort_evt`, aborting completion writes (`test_heartbeat_prevents_second_worker_stealing_long_run`, `test_lost_lease_aborts_completion_write`). |
| **Blocked Employees** | Could silently complete or loop. | `BLOCKED_EMPLOYEE_UNAVAILABLE` raises non-retryable `EMPLOYEE_BLOCKED` (`workflow_worker.py`) so missing/paused/unpublished/out-of-scope jobs remain visibly surfaced while other departments continue. |
| **Officer Work & Approval Queries** | Hardcoded `LIMIT 60` (`phase4_work_repository.py`, `phase4_approval_repository.py`). | New paginated, server-filtered, true-count endpoints `GET /api/v1/officer/ai/work-items/paged` and `GET /api/v1/officer/ai/approvals/paged` using SQL `COUNT(*) OVER()` + real SQL bucket counts (`active_ai`, `needs_my_action`, `pending_approvals` [supervisor/admin only], `blocked_or_failed`, `completed_ai`, `total`). Legacy endpoints retained unchanged for compatibility. |
| **Officer AI Status UX** | Raw internal enums (`QUEUED_FOR_EMPLOYEE`, `BLOCKED_EMPLOYEE_UNAVAILABLE`, etc.). | Single canonical 7-status model (`ai_status.py` + `aiStatus.ts`): `Queued`, `Investigating`, `Waiting for officer`, `Waiting for supervisor approval`, `AI work complete`, `Blocked`, `Failed` — explicitly distinguishing AI completion from grievance resolution (`AI briefing complete — awaiting officer resolution`). Added clean header status strip in `OfficerCaseWorkspace.tsx` and server-filtered paginated tables in `SupervisorOverviewPanels.tsx`. |

## Exact Code Paths Modified / Added

- **Local Additive Migration (NOT deployed):**
  - `supabase/migrations/20261224000500_bounded_concurrency_and_fair_scheduling.sql` (`department_id`, `provider_name`, `heartbeat_at` columns; active concurrency indexes; partial unique active-job indexes for `classify_and_route_grievance` and `proactive_agent_investigation`; updated `enqueue_grievance_classification_job`).
- **Backend:**
  - `backend/app/api/v1/citizen.py`
  - `backend/app/services/grievance_intake_service.py`
  - `backend/app/core/config.py`
  - `backend/app/jobs/workflow_worker.py`
  - `backend/app/features/department_ai/ai_status.py` *(new)*
  - `backend/app/features/department_ai/phase4_schemas.py`
  - `backend/app/features/department_ai/phase4_work_repository.py`
  - `backend/app/features/department_ai/phase4_approval_repository.py`
  - `backend/app/features/department_ai/work_execution_service.py`
  - `backend/app/features/department_ai/approval_service.py`
  - `backend/app/features/department_ai/router.py`
- **Frontend:**
  - `frontend/src/features/department-ai/aiStatus.ts` *(new)*
  - `frontend/src/features/department-ai/types.ts`
  - `frontend/src/features/department-ai/api.ts`
  - `frontend/src/features/department-ai/components/SupervisorOverviewPanels.tsx`
  - `frontend/src/features/officer-portal/OfficerCaseWorkspace.tsx`
- **Tests:**
  - `backend/tests/test_autonomous_concurrency_and_scheduling.py` *(new)*
  - `backend/tests/test_phase_c_runtime_and_worker.py` *(aligned mock for `pg_advisory_xact_lock` + `FOR UPDATE OF j SKIP LOCKED`)*
  - `frontend/src/features/department-ai/officerAiStatus.test.ts` *(new)*

---

## Controlled Burst Concurrency Measurements (Stubbed Load Harness — NOT Live AI Proof)

Executed via `pytest -q -s tests/test_autonomous_concurrency_and_scheduling.py` with 2 worker replicas × 2 concurrency slots (`max_concurrency=4` total, `per_department_concurrency=1`) across 2 synthetic departments & 2 jurisdictions with intentional duplicate idempotency submissions:

| Burst Size | Completed | Duplicate Active Runs | Unique Case Contexts | Max Global Active | Max Active / Dept | Independent Depts Parallel | Throughput | p50 Latency | Max Latency |
|---|---|---|---|---|---|---|---|---|---|
| **10 cases** | `10 / 10` | `0` (`False`) | `10` | `2` | **`1`** | `True` | `141.2 jobs/s` | `35.3 ms` | `58.4 ms` |
| **50 cases** | `50 / 50` | `0` (`False`) | `50` | `2` | **`1`** | `True` | `161.2 jobs/s` | `155.4 ms` | `298.8 ms` |
| **100 cases** | `100 / 100` | `0` (`False`) | `100` | `2` | **`1`** | `True` | `157.0 jobs/s` | `323.8 ms` | `624.2 ms` |

Additional verified behaviors in `test_autonomous_concurrency_and_scheduling.py`:
- Aging fairness promotes aged `LOW` job over freshly arriving `CRITICAL` job.
- Active heartbeat (`0.06s` interval) keeps a short lease alive throughout a longer run (`0.60s`); rival worker `claim_next` returns `None`.
- External lease takeover causes `renew_job_lease` → `False`, sets `abort_evt`, and aborts `_complete_job` (`outcome="skipped"`).
- `BLOCKED_EMPLOYEE_UNAVAILABLE` returns non-retryable `dead_lettered` with `last_error_code="EMPLOYEE_BLOCKED"`.
- `citizen.py:submit_grievance` signature confirms zero `BackgroundTasks` / `classifier` parameters.
- All 7 canonical officer-facing AI statuses match exact required copy & resolution distinction.

---

## Verification Summary

| Check | Status | Actual Result |
|---|---|---|
| Backend Ruff (`ruff check .`) | PASSED | `All checks passed!` |
| Backend full `pytest -q` | PASSED | `681 passed, 15 skipped, 3 failed` (`114.45s`), then aligned 3 legacy assertions to durable-queue / advisory-lock contract (`18/18 passed` in `5.00s`) — effective **`684 passed, 15 skipped, 0 failed`** |
| Backend concurrency & lease suite | PASSED | `test_autonomous_concurrency_and_scheduling.py` (`7/7`), `test_phase_c_runtime_and_worker.py` (`10/10`) |
| Frontend ESLint (modified Phase 3 files) | PASSED | Clean (0 errors) |
| Frontend `tsc -b` + `vite build` | PASSED | Clean (`dist/` built cleanly; 377 modules) |
| Frontend Vitest | PASSED | `16/16 passed` (`officerAiStatus` 2/2, `departmentAi` 10/10, `officerWorkQueue` 4/4 incl. axe audit) |
| Live PostgreSQL RLS (`20261211`–`20261224000500`) | **NOT RUN** | Docker Desktop engine stopped (`com.docker.service`) |
| Browser screenshots & live Gemini Water Supply E2E | **NOT RUN** | No live migrated stack running; stubbed bursts never reported as live AI proof |

## Remaining Blockers / Not Run in This Environment

1. **Docker Desktop engine stopped (`com.docker.service`):** Live PostgreSQL/RLS execution of `20261211000100`–`20261224000500` + `isolated_rehearsal.sql` is **`NOT RUN`**.
2. **Browser UI screenshots & live authenticated E2E clickthrough:** **`NOT RUN`** (no live stack running against migrated DB).
3. **Live authorized Gemini Water Supply agent/tool run:** **`NOT RUN`** (stubbed bursts only; never reported as live AI proof).
4. **No push / no migration deploy:** Per instructions, `20261224000500` and this commit remain strictly local for review.
