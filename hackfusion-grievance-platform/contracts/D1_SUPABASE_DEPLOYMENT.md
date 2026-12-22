# D1 Supabase Deployment Checklist

- **Migration file:** `supabase/migrations/20261222000100_d1_agent_memory_and_feedback.sql`
- **Status on hosted Supabase:** **NOT applied** (verified read-only).
- **Tables added:** `app.agent_memory_records`, `app.agent_feedback_records`, `app.proactive_scan_state` (additive only; zero mutations to existing tables).

## 1. Preflight (Read-Only)
```sql
SELECT to_regclass('app.agent_memory_records') AS memory_tbl,
       to_regclass('app.agent_feedback_records') AS feedback_tbl,
       to_regclass('app.proactive_scan_state') AS scan_tbl;

SELECT COUNT(*) AS departments_count FROM app.departments;
SELECT COUNT(*) AS published_agents_count
FROM app.department_agents
WHERE status = 'active' AND active_published_revision_id IS NOT NULL;
```
Expected before apply: all three `to_regclass` values return `NULL`; `departments_count = 20`; `published_agents_count = 4` (`D001`, `D002`, `D005`, `D007`).

## 2. Apply (When Explicitly Authorized)
Apply only `20261222000100_d1_agent_memory_and_feedback.sql` inside a single transaction via your approved Supabase migration runner.

## 3. Post-Deployment Verification (Read-Only)
```sql
SELECT relname, relrowsecurity, relforcerowsecurity
FROM pg_class c
JOIN pg_namespace n ON n.oid = c.relnamespace
WHERE n.nspname = 'app'
  AND c.relname IN ('agent_memory_records', 'agent_feedback_records', 'proactive_scan_state')
ORDER BY relname;
```
Confirm all three tables exist with `relrowsecurity = true` and `relforcerowsecurity = true`.

## 4. Rollback Considerations
Because the migration is strictly additive and no existing tables are modified, rollback (if ever required) drops only those three newly created tables:
```sql
DROP TABLE IF EXISTS app.proactive_scan_state;
DROP TABLE IF EXISTS app.agent_feedback_records;
DROP TABLE IF EXISTS app.agent_memory_records;
```

## 5. Safe Workflow Worker Verification
The hosted queue currently holds `19 PENDING` and `1 LEASED` `classify_and_route_grievance` jobs plus `1 PENDING` legacy `department_ai_turn` job (legacy type is failed non-retryably by design).
To verify a single job safely in an isolated environment:
```powershell
cd backend
.\.venv\Scripts\python.exe -m app.jobs.workflow_worker --once --max-jobs 1
```
Keep `PROACTIVE_MONITORING_ENABLED=false` until explicitly authorized.
