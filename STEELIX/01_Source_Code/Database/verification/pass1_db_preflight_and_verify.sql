-- LokSuno Pass 1 — Read-Only Preflight & Post-Migration Verification SQL (WP9)
-- Execute in Supabase SQL Editor (privileged role). ZERO writes in this file.

-- =============================================================================
-- 1. PREFLIGHT: Roles, Privileges & Duplicate Active Assignments
-- =============================================================================
SELECT current_user, session_user, version();

SELECT rolname, rolsuper, rolbypassrls, rolcreaterole, rolcreatedb
FROM pg_roles
WHERE rolname IN ('loksuno_service_worker', 'hackfusion_app', 'authenticated', 'anon')
ORDER BY rolname;

-- Must return 0 rows before applying 20261221000100 (uq_grievance_single_active_assignment).
SELECT grievance_id, COUNT(*) AS active_count
FROM app.grievance_assignments
WHERE effective_to IS NULL
GROUP BY grievance_id
HAVING COUNT(*) > 1;

-- =============================================================================
-- 2. TABLE & COLUMN READINESS CHECK (Before & After 20261221000100 / 20261222000100)
-- =============================================================================
SELECT table_schema, table_name
FROM information_schema.tables
WHERE table_schema = 'app'
  AND table_name IN (
      'operational_action_receipts',
      'field_delegations',
      'operational_policy_decisions',
      'agent_memory_records',
      'agent_feedback_records',
      'proactive_scan_state',
      'outbox_events',
      'workflow_jobs'
  )
ORDER BY table_name;

SELECT column_name, data_type, is_nullable
FROM information_schema.columns
WHERE table_schema = 'app'
  AND table_name = 'staff_assignments'
  AND column_name IN ('expires_at', 'availability_status')
ORDER BY column_name;

-- =============================================================================
-- 3. RLS & LEAST-PRIVILEGE GRANTS CHECK FOR loksuno_service_worker
-- =============================================================================
SELECT schemaname, tablename, policyname, roles, cmd
FROM pg_policies
WHERE schemaname = 'app'
  AND tablename IN (
      'operational_action_receipts',
      'field_delegations',
      'operational_policy_decisions',
      'agent_memory_records',
      'agent_feedback_records',
      'proactive_scan_state',
      'outbox_events'
  )
ORDER BY tablename, policyname;

SELECT table_name, privilege_type
FROM information_schema.role_table_grants
WHERE grantee = 'loksuno_service_worker'
  AND table_schema = 'app'
  AND table_name IN (
      'operational_action_receipts',
      'field_delegations',
      'operational_policy_decisions',
      'agent_memory_records',
      'agent_feedback_records',
      'proactive_scan_state',
      'outbox_events'
  )
ORDER BY table_name, privilege_type;

-- =============================================================================
-- 4. WORKFLOW QUEUE, STALE LEASES & LEGACY JOB AUDIT
-- =============================================================================
SELECT job_type, status, COUNT(*) AS job_count, MIN(created_at) AS oldest_created_at
FROM app.workflow_jobs
GROUP BY job_type, status
ORDER BY job_type, status;

SELECT id, job_type, status, attempt_count, lease_owner, lease_until, last_error_code
FROM app.workflow_jobs
WHERE status = 'LEASED' AND (lease_until IS NULL OR lease_until < now())
ORDER BY updated_at ASC
LIMIT 25;

-- Check workflow_jobs status CHECK constraint includes CANCELLED.
SELECT conname, pg_get_constraintdef(oid) AS definition
FROM pg_constraint
WHERE conrelid = 'app.workflow_jobs'::regclass
  AND contype = 'c';

-- =============================================================================
-- 5. FOUR-DEPARTMENT AI EMPLOYEE READINESS (D001, D002, D005, D007)
-- =============================================================================
SELECT
    UPPER(d.source_department_id) AS dept_code,
    d.department_name,
    da.employee_name,
    da.status AS employee_status,
    da.scope_mode,
    rev.revision_number,
    CASE WHEN jsonb_typeof(rev.config_snapshot->'tool_grants') = 'array'
         THEN jsonb_array_length(rev.config_snapshot->'tool_grants') ELSE 0 END AS tool_count,
    (SELECT COUNT(*) FROM app.department_knowledge_sources s
     WHERE s.department_id = d.id AND s.is_active AND s.deleted_at IS NULL AND s.revoked_at IS NULL)
        AS active_knowledge_sources
FROM app.departments d
LEFT JOIN app.department_agents da ON da.department_id = d.id
LEFT JOIN app.department_agent_revisions rev ON rev.id = da.active_published_revision_id
WHERE UPPER(d.source_department_id) IN ('D001', 'D002', 'D005', 'D007')
ORDER BY dept_code;
