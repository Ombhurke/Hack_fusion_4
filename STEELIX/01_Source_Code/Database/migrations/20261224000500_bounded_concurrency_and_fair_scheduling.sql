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
--    while preserving its exact live return signature, authorization checks, workflow_runs row,
--    and execution_events audit entry.
DO $$
BEGIN
    IF to_regprocedure('app.enqueue_grievance_classification_job(uuid,text)') IS NOT NULL THEN
        CREATE OR REPLACE FUNCTION app.enqueue_grievance_classification_job(
            p_grievance_id uuid,
            p_idempotency_key text
        )
        RETURNS TABLE(workflow_run_id uuid, workflow_job_id uuid, correlation_id uuid)
        LANGUAGE plpgsql
        SECURITY DEFINER
        SET search_path TO ''
        AS $fn$
        DECLARE
            v_actor_id uuid;
            v_grievance app.grievances%ROWTYPE;
            v_existing_job app.workflow_jobs%ROWTYPE;
            v_wf_run app.workflow_runs%ROWTYPE;
            v_corr_id uuid;
            v_wf_run_id uuid;
            v_wf_job_id uuid;
        BEGIN
            v_actor_id := app.current_actor_id();
            IF v_actor_id IS NULL THEN
                RAISE EXCEPTION 'Authenticated actor claim is required.' USING ERRCODE = '42501';
            END IF;

            SELECT * INTO v_grievance FROM app.grievances g WHERE g.id = p_grievance_id;
            IF NOT FOUND THEN
                RAISE EXCEPTION 'Grievance % not found.', p_grievance_id USING ERRCODE = 'P0002';
            END IF;

            IF v_grievance.citizen_user_id <> v_actor_id
               AND NOT app.is_platform_admin(v_actor_id)
               AND NOT EXISTS (
                   SELECT 1 FROM app.staff_assignments sa
                   WHERE sa.user_id = v_actor_id
                     AND sa.is_active = true
                     AND sa.role IN ('officer', 'supervisor', 'admin')
                     AND sa.department_id = v_grievance.department_id
               ) THEN
                RAISE EXCEPTION 'Not authorized to enqueue classification for this grievance.'
                    USING ERRCODE = '42501';
            END IF;

            SELECT * INTO v_existing_job
            FROM app.workflow_jobs wj
            WHERE wj.idempotency_key = p_idempotency_key;

            IF NOT FOUND THEN
                SELECT * INTO v_existing_job
                FROM app.workflow_jobs wj
                WHERE wj.grievance_id = p_grievance_id
                  AND wj.job_type = 'classify_and_route_grievance'
                  AND wj.status IN ('PENDING', 'LEASED', 'FAILED')
                ORDER BY wj.created_at DESC
                LIMIT 1;
            END IF;

            IF FOUND THEN
                SELECT * INTO v_wf_run FROM app.workflow_runs wr WHERE wr.id = v_existing_job.workflow_run_id;
                RETURN QUERY SELECT v_wf_run.id, v_existing_job.id, v_wf_run.correlation_id;
                RETURN;
            END IF;

            v_corr_id := gen_random_uuid();

            INSERT INTO app.workflow_runs (
                grievance_id, workflow_name, status, correlation_id, started_at
            )
            VALUES (
                p_grievance_id, 'grievance_classification_and_dispatch', 'QUEUED', v_corr_id, now()
            )
            RETURNING id INTO v_wf_run_id;

            INSERT INTO app.workflow_jobs (
                job_type, grievance_id, department_id, workflow_run_id, idempotency_key, status, attempt_count
            )
            VALUES (
                'classify_and_route_grievance', p_grievance_id, v_grievance.department_id, v_wf_run_id, p_idempotency_key, 'PENDING', 0
            )
            RETURNING id INTO v_wf_job_id;

            INSERT INTO app.execution_events (
                workflow_run_id, grievance_id, event_type, actor_kind, actor_id, correlation_id, safe_payload
            )
            VALUES (
                v_wf_run_id,
                p_grievance_id,
                'grievance.classification_enqueued',
                'system',
                v_actor_id::text,
                v_corr_id,
                jsonb_build_object(
                    'grievance_id', p_grievance_id,
                    'workflow_job_id', v_wf_job_id,
                    'idempotency_key', p_idempotency_key
                )
            );

            RETURN QUERY SELECT v_wf_run_id, v_wf_job_id, v_corr_id;
        END;
        $fn$;
    END IF;
END
$$;
