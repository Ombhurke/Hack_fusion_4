-- Local Additive Migration (NOT applied to hosted Supabase; NOT pushed).
-- Phase 2: Durable bounded concurrency, lease heartbeat, and active-job deduplication.
--
-- Depends on:
--   20261127000700_app_ai_workflow_audit_notifications.sql (app.workflow_jobs)
--   20261204000100_grievance_classification_and_dispatch.sql (enqueue_grievance_classification_job)

-- 1. Optional denormalized scheduling columns on app.workflow_jobs
ALTER TABLE app.workflow_jobs
    ADD COLUMN IF NOT EXISTS department_id uuid NULL REFERENCES app.departments(id) ON DELETE SET NULL,
    ADD COLUMN IF NOT EXISTS provider_name text NULL,
    ADD COLUMN IF NOT EXISTS heartbeat_at timestamptz NULL;

-- Backfill department_id from existing grievances where unset.
UPDATE app.workflow_jobs j
SET department_id = g.department_id
FROM app.grievances g
WHERE j.grievance_id = g.id
  AND j.department_id IS NULL;

-- 2. Bounded concurrency lookup indexes
CREATE INDEX IF NOT EXISTS idx_workflow_jobs_active_dept
    ON app.workflow_jobs (department_id, status, lease_until)
    WHERE status = 'LEASED';

CREATE INDEX IF NOT EXISTS idx_workflow_jobs_active_provider
    ON app.workflow_jobs (provider_name, status, lease_until)
    WHERE status = 'LEASED';

CREATE INDEX IF NOT EXISTS idx_workflow_jobs_claim_priority
    ON app.workflow_jobs (status, next_retry_at, created_at)
    WHERE status IN ('PENDING', 'FAILED', 'LEASED');

-- 3. Prevent duplicate active classification / proactive jobs per grievance
--    (Justified independent work-item tasks remain allowed via distinct idempotency keys.)
CREATE UNIQUE INDEX IF NOT EXISTS uq_workflow_jobs_active_classify_per_grievance
    ON app.workflow_jobs (grievance_id, job_type)
    WHERE grievance_id IS NOT NULL
      AND job_type = 'classify_and_route_grievance'
      AND status IN ('PENDING', 'LEASED', 'FAILED');

CREATE UNIQUE INDEX IF NOT EXISTS uq_workflow_jobs_active_proactive_per_grievance
    ON app.workflow_jobs (grievance_id, job_type)
    WHERE grievance_id IS NOT NULL
      AND job_type = 'proactive_agent_investigation'
      AND status IN ('PENDING', 'LEASED', 'FAILED');

-- 4. Update enqueue_grievance_classification_job to persist department_id for fast fair scheduling
DO $$
BEGIN
    IF to_regprocedure('app.enqueue_grievance_classification_job(uuid,text)') IS NOT NULL THEN
        CREATE OR REPLACE FUNCTION app.enqueue_grievance_classification_job(
            p_grievance_id uuid,
            p_idempotency_key text
        )
        RETURNS uuid
        LANGUAGE plpgsql
        SECURITY DEFINER
        SET search_path = ''
        AS $fn$
        DECLARE
            v_job_id uuid;
            v_dept_id uuid;
        BEGIN
            SELECT g.department_id INTO v_dept_id
            FROM app.grievances g
            WHERE g.id = p_grievance_id;

            INSERT INTO app.workflow_jobs (
                job_type,
                grievance_id,
                department_id,
                idempotency_key,
                status,
                next_retry_at
            )
            VALUES (
                'classify_and_route_grievance',
                p_grievance_id,
                v_dept_id,
                p_idempotency_key,
                'PENDING',
                now()
            )
            ON CONFLICT (idempotency_key) DO NOTHING
            RETURNING id INTO v_job_id;

            IF v_job_id IS NULL THEN
                SELECT j.id INTO v_job_id
                FROM app.workflow_jobs j
                WHERE j.idempotency_key = p_idempotency_key
                   OR (
                       j.grievance_id = p_grievance_id
                       AND j.job_type = 'classify_and_route_grievance'
                       AND j.status IN ('PENDING', 'LEASED', 'FAILED')
                   )
                ORDER BY j.created_at DESC
                LIMIT 1;
            END IF;

            RETURN v_job_id;
        END;
        $fn$;
    END IF;
END
$$;
