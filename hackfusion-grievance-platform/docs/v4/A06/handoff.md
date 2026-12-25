# LokSuno v4 Ticket A06 Handoff — Work Orders and Dependencies

## 1. Assignment & Branch Context
- **Owner:** Developer A (`Jaykrishna`)
- **Ticket:** `A06` — Work orders and dependencies (`Phase 3 / CP07–11 / G04, G14, X26`)
- **Branch:** `jk-verified` (following A05 commit `f034140`)
- **Additive Migration:** `supabase/migrations/20261226000500_v4_a06_work_orders_and_dependencies.sql` (strictly ordered after `20261226000400_v4_a05_contractor_eligibility.sql`)

## 2. Exported Interfaces & Modules
- **`backend/app/features/v4_task_plan/`**:
  - `dag.py`: acyclic dependency validation via `validate_c2_task_dag`, parallel execution waves (`compute_topological_waves`), and prerequisite revision invalidation propagation (`recompute_task_readiness_and_blockers`).
  - `service.py`: `WorkOrderPlanService` providing `create_plan`, `review_task_for_dispatch`, `prepare_dispatch_request` (**A06 -> A07 dispatch port** with common-incident dedup key), `record_task_lifecycle_event` (supporting separate `receipt_at`, `accepted_at`, `promised_completion_at`, `actual_completed_at`, manual completion, decline, delay progress, rework, failure invalidation, and cancel), `repin_downstream_prerequisite`, `grant_prerequisite_exception`, and `emit_completion_for_a08` (**A06 -> A08 mandatory-task check**).
- **`backend/app/features/department_ai/v4_task_adapter.py`**:
  - Bridges `FieldWorkTaskRecord` into `WorkOrderPlanService` cleanly without modifying `fieldwork_service.py` mail methods prior to A07.
- **Scoped UI Export (`frontend/src/features/v4-work-orders/`):**
  - `V4WorkOrdersPanel.tsx`, `types.ts`, `index.ts`, `v4WorkOrders.test.tsx`: Fieldwork & Communications views with role-scoped actions, due times, dependency blockers, proof references, common-incident dedup keys, and event history (`App.tsx` untouched).
