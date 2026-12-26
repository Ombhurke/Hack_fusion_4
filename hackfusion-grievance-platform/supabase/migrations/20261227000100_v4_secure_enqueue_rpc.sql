-- Forward Additive Migration (LokSuno v4.1 intake-to-worker durable enqueue fix).
--
-- Problem:
--   Manual and Sahayak citizen intake run inside `open_rls_transaction` (`authenticated` role).
--   `authenticated` has NO INSERT/UPDATE privileges on `app.v4_workflow_threads` or
--   `app.workflow_jobs`, and NO EXECUTE privilege on `app.v4_acquire_ordered_locks`.
--   Calling `PostgresV4RuntimeStore.enqueue_durable_step_in_tx` directly from intake threw
--   `InsufficientPrivilege`, which the savepoint caught and silently dropped.
--
-- Solution (mirrors `app.enqueue_grievance_classification_job`):
--   1. Add narrow `SECURITY DEFINER` RPC `app.enqueue_v4_workflow_step(uuid, text)` with
--      `SET search_path = ''`, restricted EXECUTE (`authenticated`, `loksuno_service_worker` only),
--      server-derived department / graph revision / published employee revision pin, strict actor
--      ownership verification, canonical lock ordering, and full idempotency.
--   2. Add unique index on `app.v4_investigation_read_results (investigation_run_id, branch_name)`
--      so branch telemetry writes are idempotent across retries.
--
-- Preserves all prior migrations, RLS policies, and least-privilege table grants.
-- Does NOT grant INSERT/UPDATE on `app.v4_workflow_threads` or `app.workflow_jobs` to `authenticated`.

CREATE UNIQUE INDEX IF NOT EXISTS uq_v4_investigation_read_results_run_branch
    ON app.v4_investigation_read_results (investigation_run_id, branch_name);

CREATE OR REPLACE FUNCTION app.enqueue_v4_workflow_step(
    p_grievance_id uuid,
    p_idempotency_key text
)
RETURNS TABLE(
    thread_id uuid,
    workflow_job_id uuid,
    workflow_epoch integer,
    department_code text,
    pinned_graph_revision text,
    published_revision_id uuid,
    was_enqueued boolean
)
LANGUAGE plpgsql
SECURITY DEFINER
SET search_path = ''
AS $function$
DECLARE
    v_actor_id uuid;
    v_is_worker boolean := false;
    v_key text;
    v_grievance app.grievances%ROWTYPE;
    v_dept_code text;
    v_case_id text;
    v_graph_rev CONSTANT text := 'v4-a03-investigation-v1';
    v_pub_rev_id uuid;
    v_pub_rev_num integer;
    v_pub_rev_sha text;
    v_thread app.v4_workflow_threads%ROWTYPE;
    v_existing_job app.workflow_jobs%ROWTYPE;
    v_job_id uuid;
    v_corr_id uuid;
    v_actor_label text;
BEGIN
    v_key := pg_catalog.btrim(COALESCE(p_idempotency_key, ''));
    IF pg_catalog.char_length(v_key) < 1 OR pg_catalog.char_length(v_key) > 200 THEN
        RAISE EXCEPTION 'Idempotency key must be between 1 and 200 characters.'
            USING ERRCODE = '22023';
    END IF;

    -- Recognize trusted backend worker only when running under the provisioned worker role
    -- AND explicit backend_worker context AND NOT under an authenticated JWT role claim.
    v_is_worker := (
        pg_catalog.current_setting('app.execution_context', true) = 'backend_worker'
        AND pg_catalog.current_setting('role', true) = 'loksuno_service_worker'
        AND pg_catalog.current_setting('request.jwt.claim.role', true) IS DISTINCT FROM 'authenticated'
    );

    v_actor_id := app.current_actor_id();
    IF NOT v_is_worker AND v_actor_id IS NULL THEN
        RAISE EXCEPTION 'Authenticated actor claim is required.'
            USING ERRCODE = '42501';
    END IF;

    SELECT * INTO v_grievance
    FROM app.grievances g
    WHERE g.id = p_grievance_id;

    IF NOT FOUND THEN
        RAISE EXCEPTION 'Grievance % not found.', p_grievance_id
            USING ERRCODE = 'P0002';
    END IF;

    -- Strict authorization for non-worker callers: owner, platform admin, or active scoped staff.
    IF NOT v_is_worker
       AND v_grievance.citizen_user_id <> v_actor_id
       AND NOT app.is_platform_admin(v_actor_id)
       AND NOT EXISTS (
           SELECT 1
           FROM app.staff_assignments sa
           WHERE sa.user_id = v_actor_id
             AND sa.is_active = true
             AND (sa.expires_at IS NULL OR sa.expires_at > pg_catalog.now())
             AND sa.role IN ('officer', 'supervisor', 'admin')
             AND sa.department_id = v_grievance.department_id
       ) THEN
        RAISE EXCEPTION 'Not authorized to enqueue V4 workflow for this grievance.'
            USING ERRCODE = '42501';
    END IF;

    -- Server-derive canonical department code and active published employee revision pin.
    SELECT COALESCE(d.source_department_id, 'UNASSIGNED')
    INTO v_dept_code
    FROM app.departments d
    WHERE d.id = v_grievance.department_id;
    v_dept_code := COALESCE(v_dept_code, 'UNASSIGNED');

    SELECT da.active_published_revision_id, dar.revision_number, dar.content_sha256
    INTO v_pub_rev_id, v_pub_rev_num, v_pub_rev_sha
    FROM app.department_agents da
    LEFT JOIN app.department_agent_revisions dar
      ON dar.id = da.active_published_revision_id
    WHERE da.department_id = v_grievance.department_id
      AND da.status = 'active'
    LIMIT 1;

    v_case_id := p_grievance_id::text;

    -- Canonical lock ordering (`case -> incident -> task -> outbox`).
    PERFORM app.v4_acquire_ordered_locks(v_case_id, NULL, NULL, NULL);

    -- Create thread once per canonical case; keep existing epoch/status/history intact.
    INSERT INTO app.v4_workflow_threads (
        case_id,
        grievance_id,
        department_code,
        pinned_graph_revision,
        checkpoint_cursor,
        checkpoint_payload,
        status
    )
    VALUES (
        v_case_id,
        p_grievance_id,
        v_dept_code,
        v_graph_rev,
        'intake_submitted',
        pg_catalog.jsonb_strip_nulls(
            pg_catalog.jsonb_build_object(
                'department_code', v_dept_code,
                'pinned_revision_id', v_pub_rev_id,
                'pinned_revision_number', v_pub_rev_num,
                'pinned_revision_sha256', v_pub_rev_sha
            )
        ),
        'READY'
    )
    ON CONFLICT (case_id) DO NOTHING;

    SELECT * INTO v_thread
    FROM app.v4_workflow_threads t
    WHERE t.case_id = v_case_id
    FOR UPDATE;

    -- Refresh server-derived department/revision pin ONLY while thread has not yet executed.
    IF v_thread.status = 'READY' AND v_thread.revision = 0 THEN
        UPDATE app.v4_workflow_threads t
        SET department_code = v_dept_code,
            grievance_id = COALESCE(t.grievance_id, p_grievance_id),
            checkpoint_payload = COALESCE(t.checkpoint_payload, '{}'::jsonb) || pg_catalog.jsonb_strip_nulls(
                pg_catalog.jsonb_build_object(
                    'department_code', v_dept_code,
                    'pinned_revision_id', v_pub_rev_id,
                    'pinned_revision_number', v_pub_rev_num,
                    'pinned_revision_sha256', v_pub_rev_sha
                )
            ),
            updated_at = pg_catalog.now()
        WHERE t.id = v_thread.id
        RETURNING * INTO v_thread;
    END IF;

    -- Idempotency: return existing job matching key OR active/completed intake step for this grievance.
    SELECT * INTO v_existing_job
    FROM app.workflow_jobs wj
    WHERE wj.idempotency_key = v_key
    LIMIT 1;

    IF NOT FOUND THEN
        SELECT * INTO v_existing_job
        FROM app.workflow_jobs wj
        WHERE wj.grievance_id = p_grievance_id
          AND wj.job_type = 'v4_durable_workflow_step'
          AND wj.pinned_graph_revision = v_graph_rev
          AND wj.status IN ('PENDING', 'LEASED', 'COMPLETED')
        ORDER BY wj.created_at DESC
        LIMIT 1;
    END IF;

    IF FOUND THEN
        RETURN QUERY SELECT
            v_thread.id,
            v_existing_job.id,
            v_thread.epoch,
            v_thread.department_code,
            v_thread.pinned_graph_revision,
            v_pub_rev_id,
            false;
        RETURN;
    END IF;

    INSERT INTO app.workflow_jobs (
        job_type,
        grievance_id,
        department_id,
        workflow_thread_id,
        workflow_epoch,
        pinned_graph_revision,
        checkpoint_cursor,
        idempotency_key,
        status,
        attempt_count
    )
    VALUES (
        'v4_durable_workflow_step',
        p_grievance_id,
        v_grievance.department_id,
        v_thread.id,
        v_thread.epoch,
        v_graph_rev,
        'intake_submitted',
        v_key,
        'PENDING',
        0
    )
    RETURNING id INTO v_job_id;

    v_corr_id := pg_catalog.gen_random_uuid();
    v_actor_label := COALESCE(v_actor_id::text, 'backend_worker');

    INSERT INTO app.execution_events (
        grievance_id,
        event_type,
        actor_kind,
        actor_id,
        correlation_id,
        safe_payload
    )
    VALUES (
        p_grievance_id,
        'v4.workflow_step_enqueued',
        CASE WHEN v_is_worker THEN 'system' ELSE 'citizen' END,
        v_actor_label,
        v_corr_id,
        pg_catalog.jsonb_strip_nulls(
            pg_catalog.jsonb_build_object(
                'grievance_id', p_grievance_id,
                'thread_id', v_thread.id,
                'workflow_job_id', v_job_id,
                'workflow_epoch', v_thread.epoch,
                'department_code', v_dept_code,
                'pinned_graph_revision', v_graph_rev,
                'published_revision_id', v_pub_rev_id,
                'idempotency_key', v_key,
                'enqueued_via', CASE WHEN v_is_worker THEN 'worker_reconcile' ELSE 'intake_rpc' END
            )
        )
    );

    RETURN QUERY SELECT
        v_thread.id,
        v_job_id,
        v_thread.epoch,
        v_dept_code,
        v_graph_rev,
        v_pub_rev_id,
        true;
END;
$function$;

REVOKE ALL ON FUNCTION app.enqueue_v4_workflow_step(uuid, text) FROM PUBLIC, anon;
GRANT EXECUTE ON FUNCTION app.enqueue_v4_workflow_step(uuid, text) TO authenticated;
DO $$
BEGIN
    IF EXISTS (SELECT 1 FROM pg_roles WHERE rolname = 'loksuno_service_worker') THEN
        EXECUTE 'GRANT EXECUTE ON FUNCTION app.enqueue_v4_workflow_step(uuid, text) TO loksuno_service_worker';
    END IF;
END
$$;
