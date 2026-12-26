# LokSuno v4 Ticket A02 Handoff — Durable Workflow Execution

## 1. Assignment & Branch Context
- **Owner:** Developer A (`Jaykrishna`)
- **Ticket:** `A02` — Durable workflow execution (Playbook p. 8, Phase 1 / CP01 & continuation infrastructure / `G07`, `G12`, `G13`, `G19`, `G20`)
- **Branch:** `jk-verified` (branched from `master @ d118e706`, following A01 commit `dd885400`)
- **Additive Migration:** `supabase/migrations/20261226000100_v4_a02_durable_workflow_runtime.sql` (strictly ordered after `20261225000200_frontend_qa_fixes.sql`; not applied to hosted Supabase)

## 2. Exported Contracts & Adapters for A03–A10 / B01–B10
- **`app.features.v4_runtime.C1RuntimeAdapters`** (`backend/app/features/v4_runtime/adapters.py`):
  - `enqueue(...)`: idempotently registers `v4_workflow_threads`, records optional validated `C1EventEnvelope`, and queues `v4_durable_workflow_step`.
  - `resume(event)`: validates inbound `C1EventEnvelope`, deduplicates by `(event_id, idempotency_key)`, wakes matching `WAITING` records immediately, or persists `BUFFERED` in `v4_event_inbox` if the reply races ahead of wait commit.
  - `schedule(...)`: persists `EVENT` / `TIMER` / `EVENT_OR_TIMER` wait, releases active worker leases (`lease_owner = NULL`, `lease_until = NULL`), recovers any pre-buffered reply atomically, and promotes due timers via `poll_due_timers()`.
  - `cancel(...)`: cancels active waits and pending/leased/failed/dead-letter jobs cleanly for a `case_id` or `job_id`.
  - `outbox`: `C1OutboxAdapter` exposing `list_events(...)` and `mark_published(...)` backed by `v4_outbox` / `app.outbox_events`.
  - `register_b05_wake_handler(...)` & `dispatch_consultation_wake(...)`: emits canonical `consultation.timer_expired` `C1EventEnvelope` on scheduled timer wake and invokes isolated `B05` callback with `ai_provider_calls = 0`.
  - `recover_dead_letter(...)` & `reconcile_checkpoint(...)`: operator dead-letter recovery (with optional epoch increment) and external checkpoint reconciliation keyed by `stable_action_key`.
- **`app.jobs.workflow_worker.PostgresWorkflowWorker`**:
  - Preserves all legacy handlers (`classify_and_route_grievance`, `proactive_agent_investigation`, `WORK_ITEM_JOB_TYPES`, `department_ai_turn`), heartbeat lease renewal, capacity caps (`max_concurrency`, `per_department_concurrency`, `per_provider_concurrency`), and fair priority aging (`aging_priority_boost_seconds`).
  - Registers `V4_RUNTIME_JOB_TYPES` (`v4_durable_workflow_step`, `v4_scheduled_wake`), `_run_v4_runtime_job`, and `run_v4_due_timer_sweep` in `run_once`.

## 3. Verified A02 Proof & Measured Metrics
- **Lint & Format Check (clean exit 0):**
  - `ruff format --check app\features\v4_runtime app\jobs\workflow_worker.py tests\v4` — passed
  - `ruff check app\features\v4_runtime app\jobs\workflow_worker.py tests\v4` — passed
- **A02 Multi-Worker 120-Job Synthetic Proof (`test_100_plus_synthetic_jobs_across_multiple_workers_with_metrics`):**
  - **Workers / Scale:** 4 concurrent worker threads draining **120** ready synthetic jobs across `RDS`, `WTR`, `SAN`, `ELC` with shared `incident_id` locks (`inc-00..09`), controlled first-attempt transient failures, 2 stalled/expired lease recoveries, and 20 duplicate enqueue attempts
  - **Observed Metrics (`A02_MULTI_WORKER_METRICS`):**
    - `jobs_claimed`: `133`
    - `jobs_completed`: `120`
    - `effective_action_count`: `120` (**1 committed effect per intent**)
    - `lease_renewals`: `131`
    - `duplicate_attempts`: `20`
    - `expired_leases_recovered`: `2`
    - `jobs_failed_retryable`: `11`
    - `jobs_dead_lettered`: `0`
    - `orphaned_running_jobs`: `0`
    - `provider_calls_while_waiting`: `0`
    - `avg_recovery_time_ms`: `10000.0` (`max_recovery_time_ms`: `10000.0`)
    - `avg_queue_age_ms`: `9932.331` (`max_queue_age_ms`: `11000.0`)
- **Additional Verified Scenarios (`tests/v4/A02/test_a02_durable_runtime.py`):**
  - Cold restart persistence (`export_snapshot()` -> `from_snapshot()`), expired lease recovery, and external checkpoint reconciliation via `stable_action_key` without duplicate execution.
  - Stale worker fencing (`StaleWorkerFenceError` on expired worker heartbeat/wait/completion).
  - Pre-wait reply arrival buffering & deterministic wake recovery.
  - Isolated 7-day `VirtualClock` consultation timer wake (`consultation.timer_expired`) invoking a `B05` callback with `ai_provider_calls == 0`.
  - Pinned graph revision execution + authority/epoch fail-closed enforcement (`AuthorityCheckFailedError`).
  - Preserved uncertain provider receipts (`DISPATCHED_UNCERTAIN`), bounded retry exhaustion -> `DEAD_LETTER`, and operator recovery (`recover_dead_letter`).
  - Canonical lock hierarchy enforcement (`case -> incident -> task -> outbox`) raising `LockOrderingViolationError` on out-of-order locking.
  - `PostgresWorkflowWorker` dispatch & `run_v4_due_timer_sweep` integration.

## 4. Preservation Notes
- Developer B modules (`lifecycle_evidence_service.py`, `ai_case/resolution_service.py`, `notifications/service.py`), frontend shell / `App.tsx`, existing migrations, and hosted Supabase were untouched.
