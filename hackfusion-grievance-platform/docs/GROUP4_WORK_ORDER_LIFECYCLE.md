# GROUP 4: Work Order Lifecycle & State Machine

## 1. Validated Lifecycle Statuses
`app.work_orders.status` enforces a strict PostgreSQL check constraint and service transition map covering:
- `DRAFT`
- `READY_FOR_ASSIGNMENT`
- `ASSIGNED`
- `AWAITING_CONFIRMATION`
- `ACCEPTED`
- `REJECTED`
- `IN_PROGRESS`
- `ON_HOLD`
- `COMPLETION_SUBMITTED`
- `COMPLETED` (terminal)
- `OVERDUE`
- `CANCELLED` (terminal)
- `REASSIGNED` (terminal — creates a linked replacement work order via `reassigned_from_id`)

## 2. Duplicate Prevention, Idempotency & Concurrency
- **Single Active Order Per Grievance:** Partial unique index `uq_work_order_active_grievance` on `app.work_orders (grievance_id) WHERE status NOT IN ('COMPLETED', 'CANCELLED', 'REASSIGNED')`.
- **Optimistic Locking:** `version` column increments on every mutation; optional `expected_version` rejects stale concurrent requests with `409 Conflict`.
- **Idempotency:** `idempotency_key` unique constraints prevent duplicate work order creation, assignment dispatch, and domain event duplication.

## 3. Acknowledgement vs Communication Delivery
- Assigning a contractor sets `AWAITING_CONFIRMATION` (when confirmation is awaited) and creates a synchronized Group 2 `field_visit_schedules` row plus Group 3 `contractor_assignments` row.
- Communication delivery (`SENT` or `PROVIDER_NOT_CONFIGURED`) is stored independently of `contractor_response`. A work order only enters `ACCEPTED` upon explicit acceptance (`contractor_respond` or `POST /api/v1/officer/work-orders/{id}/acknowledgement`).
- Completion requires verified evidence review (`PENDING_REVIEW` completion evidence blocks direct transition to `COMPLETED`).
