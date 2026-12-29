# GROUP 4: Security, Authorization & PostgreSQL RLS

## 1. Authentication & Three-Role RBAC
- All Group 4 routes depend on `get_current_citizen` (verified Supabase JWT via JWKS) and enforce server-side staff role checks (`resolve_staff_scopes`) inside `open_rls_transaction(actor.user_id)`.
- Frontend role hints are never trusted; Citizens and cross-department/cross-jurisdiction Officers receive `403 Forbidden` or empty RLS-filtered scope (`404 Not Found` on out-of-scope resources).

## 2. Database Row-Level Security & Least Privilege
- **`app.field_contacts`:** Policy `field_contacts_dept_access` limits read/write to `platform_admin` or active department staff.
- **`app.work_orders`:** Policy `work_orders_staff_access` enforces active `officer`/`admin` role, matching `department_id`, and matching `jurisdiction_id` (unless `jurisdiction_id IS NULL` or `admin`).
- **`app.work_order_history`:** `SELECT` and `INSERT` only (`work_order_history_staff_access`, `work_order_history_staff_insert`) scoped via parent `app.work_orders`; immutable (no `UPDATE`/`DELETE` grants).
- **`app.work_order_discovery_logs`:** `SELECT` and `INSERT` only (`actor_user_id = app.current_actor_id()`, department officer/admin or platform admin); immutable audit snapshots.
- **`app.work_order_domain_events`:** `SELECT` and `INSERT` only (`wo_domain_events_staff_select`, `wo_domain_events_staff_insert`) scoped to department officer/admin or platform admin; deduplicated by unique `idempotency_key`.
- **`app.contractor_communication_logs`:** Retains column-scoped `GRANT UPDATE (retry_count)` (`20261229000100`) alongside `contractor_comm_logs_staff_access` so idempotent log upserts succeed without exposing immutable delivery fields to modification.
- **Worker Scope (`loksuno_service_worker`):** Background sweeps run inside `open_backend_service_transaction` (`app.execution_context = 'backend_worker'`) for `OVERDUE` and timeout event emission.

## 3. Protection of Contractor Personal Contacts
Personal email addresses and WhatsApp phone numbers on `app.field_contacts` are accessible only to authorized staff within the contractor's department via RLS + `_authorize_department`, never exposed on unauthenticated or citizen routes.
