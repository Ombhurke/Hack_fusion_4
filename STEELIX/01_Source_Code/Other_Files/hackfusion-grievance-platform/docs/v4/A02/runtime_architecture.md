# LokSuno v4 Ticket A02 — Durable Workflow Runtime Architecture

## Overview

Ticket **A02** extends LokSuno's existing PostgreSQL workflow queue (`app.workflow_jobs`, `PostgresWorkflowWorker`) with durable continuation, wait/timer scheduling, deterministic locking, transactional action intents, external checkpoint reconciliation, stale worker fencing, and operator recovery semantics for `v4` modules (`A03–A10` and `B01–B10`).

All existing leases, heartbeat renewals, `DEAD_LETTER` handling, capacity controls (`max_concurrency`, `per_department_concurrency`, `per_provider_concurrency`), and fair aging (`aging_priority_boost_seconds`) are preserved without breaking any legacy job type (`classify_and_route_grievance`, `proactive_agent_investigation`, `WORK_ITEM_JOB_TYPES`, `department_ai_turn`).

## Additive Schema (`supabase/migrations/20261226000100_v4_a02_durable_workflow_runtime.sql`)

Ordered strictly after `20261225000200_frontend_qa_fixes.sql`:

1. **`app.workflow_jobs` extensions:** `workflow_thread_id`, `workflow_epoch`, `pinned_graph_revision`, `checkpoint_cursor`, `incident_id`, `wake_at`, `cancelled_at`, `cancelled_by`, `cancel_reason`, plus wake/thread indexes.
2. **Canonical lock ordering function (`app.v4_acquire_ordered_locks`):** acquires transaction-scoped PostgreSQL advisory locks strictly in `case_id -> incident_id -> task_id -> outbox_key` rank order (`pg_advisory_xact_lock(hashtextextended(...))`).
3. **`app.v4_workflow_threads`:** enforces one logical writer per `case_id` (`UNIQUE(case_id)`), tracks monotonic `epoch` & `revision`, `pinned_graph_revision`, `authority_version`, `checkpoint_cursor`, `active_lease_owner`, and `active_lease_epoch`.
4. **`app.v4_event_inbox`:** deduplicates inbound `C1EventEnvelope` messages via `UNIQUE(event_id)` and `UNIQUE(idempotency_key)` and buffers early replies (`processing_status = 'BUFFERED'`) so replies arriving prior to wait persistence remain recoverable.
5. **`app.v4_workflow_waits`:** persists `EVENT`, `TIMER`, and `EVENT_OR_TIMER` waits after releasing the active job lease (`lease_owner = NULL`, `lease_until = NULL`) so workers never hold leases or invoke models simply to wait.
6. **`app.v4_action_intents`:** records transactional external action intents keyed by `stable_action_key`, preserves `DISPATCHED_UNCERTAIN` provider receipts, links `app.outbox_events`, and supports external checkpoint reconciliation (`checkpoint_reconciled_at`).

Row Level Security (`FORCE ROW LEVEL SECURITY`) and least-privilege grants for `loksuno_service_worker` and `authenticated` follow the existing migration conventions.

## Owned Code Layout (`backend/app/features/v4_runtime/` & `backend/app/jobs/workflow_worker.py`)

| Module | Responsibility |
| --- | --- |
| `_contracts_bridge.py` | Safe path bridge to `contracts/v4` (`C1EventEnvelope`, `C1ConsumerGuard`, `VirtualClock`) |
| `schemas.py` | Typed records (`WorkflowThreadState`, `DurableWaitRecord`, `ActionIntentRecord`, `DurableJobRecord`, `RuntimeWorkerMetrics`), `AuthorityCheckContext`, and error hierarchy (`LockOrderingViolationError`, `StaleWorkerFenceError`, `AuthorityCheckFailedError`, `UncertainReceiptError`) |
| `store.py` | `CanonicalLockManager`, `InMemoryV4RuntimeStore` (with cold-restart snapshot serialization + simulated lease expiry), and `PostgresV4RuntimeStore` |
| `adapters.py` | `C1RuntimeAdapters` (`enqueue`, `resume`, `schedule`, `cancel`, `outbox`, `poll_due_timers`, `recover_dead_letter`, `reconcile_checkpoint`, and `B05` consultation wake dispatch) |
| `runner.py` | `DurableWorkflowRunner`, `DurableExecutionContext`, pinned revision handler registry (`register_v4_worker_handler`), multi-worker thread pool drain |
| `app/jobs/workflow_worker.py` | Registers `V4_RUNTIME_JOB_TYPES` (`v4_durable_workflow_step`, `v4_scheduled_wake`), `_run_v4_runtime_job`, and `run_v4_due_timer_sweep` in `run_once` |
