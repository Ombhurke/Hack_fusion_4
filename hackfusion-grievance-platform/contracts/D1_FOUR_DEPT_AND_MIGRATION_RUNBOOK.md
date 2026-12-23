# LokSuno Runbook: Hosted Supabase Migrations, Queue Cleanup & 4-Department AI Config

> **Why this runbook is separate from backend runtime execution:**  
> Live read-only inspection confirmed the backend runtime DB role (`hackfusion_app` / `loksuno_service_worker`) has `rolsuper=false`, `rolbypassrls=false`, `rolcreatedb=false`, `rolcreaterole=false`. It rightly **cannot** execute DDL (`CREATE TABLE` / `ALTER TABLE` / `GRANT`) against hosted Supabase.  
> Run the SQL below in the **Supabase SQL Editor** (privileged migration role).

---

## Task 1 — Pending Hosted Migrations & `outbox_events`

Both migration files were updated locally to fix a **critical defect**: `FORCE ROW LEVEL SECURITY` was enabled without grants/RLS policies for `loksuno_service_worker` (which has `rolbypassrls = false`).

### Pre-check status (already verified read-only)
- Duplicate active assignments (`effective_to IS NULL`): **0 rows** (safe for unique index `uq_grievance_single_active_assignment`).
- Missing tables: `operational_action_receipts`, `field_delegations`, `operational_policy_decisions`, `agent_memory_records`, `agent_feedback_records`, `proactive_scan_state`.
- Missing column: `app.staff_assignments.expires_at`, `availability_status`.
- `app.outbox_events` privileges for `loksuno_service_worker`: **none** (`[]`).

### Apply strictly in order (Supabase SQL Editor)
1. Paste and run: `supabase/migrations/20261221000100_d3_operations_authority_sla_and_idempotency.sql`
   - *Consequence:* Adds `expires_at` & `availability_status` to `app.staff_assignments`, unique active assignment index on `app.grievance_assignments`, and 3 new RLS-forced tables with `loksuno_service_worker` grants & policies.
2. Paste and run: `supabase/migrations/20261222000100_d1_agent_memory_and_feedback.sql`
   - *Consequence:* Creates `app.agent_memory_records`, `app.agent_feedback_records`, `app.proactive_scan_state` with `FORCE ROW LEVEL SECURITY` and least-privilege `loksuno_service_worker` grants & policies. Unblocks `HTTP 503` on feedback, memory, and proactive-cursor APIs.
3. Optional (only if notification outbox drains run under `loksuno_service_worker`):
   ```sql
   GRANT SELECT, INSERT, UPDATE ON TABLE app.outbox_events TO loksuno_service_worker;
   ```
   *(Review `app.outbox_events` RLS policies before enabling outbox drain.)*

### Safe Workflow Queue Drain (Local Terminal, Opt-In)
Current hosted queue (verified read-only):
- `classify_and_route_grievance`: `1 LEASED` (stale from `2026-12-08`, `attempt_count=3`, `MALFORMED_MODEL_RESPONSE`), `19 PENDING`
- `department_ai_turn`: `1 PENDING` (legacy job type — worker fails non-retryably by design), `4 COMPLETED`

Test **one** job first (consumes LLM tokens for that 1 job):
```powershell
cd backend
.\.venv\Scripts\python.exe -m app.jobs.workflow_worker --once --max-jobs 1
```

---

## Task 2 — Configuration Checklist for the 4 AI Departments

| Code | Current Hosted State | Recommended Admin AI Studio Action (`/admin/ai-employees`) |
| :--- | :--- | :--- |
| `D001` (Public Works) | `active`, rev 1, `department_all`, **2 tools** (`case.get`, `copilot_retrieve_sop`), **0 SOPs** | Add `knowledge.retrieve`, `history.search`, `analyse_evidence`, `detect_related_incidents`, `evaluate_sla_followup` (`allow`); `status.propose`, `assignment.propose` (`require_approval`). Upload & index PWD SOPs. |
| `D002` (Water Supply) | `active`, rev 1, **`Mr. Patrick Jr.`**, **`selected_jurisdictions` (1)**, **15 tools**, **0 SOPs** | Confirm intended jurisdiction scope (`department_all` vs selected ward); optionally rename persona; add `history.search` (`allow`). Upload & index Water Supply SOPs. |
| `D005` (Electricity) | `active`, rev 1, `department_all`, **2 tools** (`case.get`, `copilot_retrieve_sop`), **0 SOPs** | Add the same read/proposal tool grants as `D001`. Upload & index Electricity SOPs. |
| `D007` (Rural Dev) | `active`, rev 2, `department_all`, **2 tools** (`case.get`, `copilot_retrieve_sop`), **1 SOP** | Add the same read/proposal tool grants as `D001`. |

*Consequence:* Publishing new revisions in `/admin/ai-employees` creates immutable new revision rows; existing historical runs stay pinned to their original revision IDs.
*Proactive monitoring:* Remains `PROACTIVE_MONITORING_ENABLED=false` by default until you explicitly enable it in your runtime `.env`.
