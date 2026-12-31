-- =============================================================================
-- Additive Migration: Atomic V4 Ownership & Prevention of Competing Legacy Jobs
-- =============================================================================
-- Root cause (LS-2026-0A928F20, LS-2026-211AB4C3):
--   At citizen intake, V4 creates app.v4_workflow_threads at 'intake_submitted'
--   alongside classify_and_route_grievance. When classification completes,
--   app.dispatch_grievance_to_department_employee_in_tx unconditionally inserted
--   a PENDING legacy 'department_employee_handle_grievance' job, competing with
--   the V4 durable owner and dead-lettering with STALE_RUNNING_WORK_ITEM.
--
-- Fix (additive, idempotent, preserves legacy-only cases & strict reassessments):
--   1. Lock app.grievances row (FOR UPDATE) to serialize concurrent intake/dispatch.
--   2. If an active/managing V4 thread owns the grievance (including intake_submitted),
--      do NOT create or requeue a competing legacy initial employee job.
--      Cancel any stale PENDING/FAILED legacy dept-dispatch job atomically,
--      keep a HANDLED work_item linkage for visibility (workflow_job_id NULL if new),
--      and record department_ai.dispatch_skipped_v4_owned.
--   3. Legacy-only grievances (no V4 thread) keep exact existing dispatch behavior.
--   4. Existing DEAD_LETTER / COMPLETED rows are preserved untouched for audit.
-- =============================================================================

CREATE OR REPLACE FUNCTION app.dispatch_grievance_to_department_employee_in_tx(
    p_grievance_id uuid,
    p_triage_run_id uuid,
    p_target_department_id uuid,
    p_workflow_run_id uuid,
    p_correlation_id uuid,
    p_actor_id uuid
)
RETURNS TABLE(
    dispatch_status text,
    target_agent_id uuid,
    target_revision_id uuid,
    work_item_id uuid,
    dispatch_job_id uuid
)
LANGUAGE plpgsql
SECURITY DEFINER
SET search_path TO ''
AS $function$
DECLARE
    v_g app.grievances%ROWTYPE;
    v_agent app.department_agents%ROWTYPE;
    v_rev app.department_agent_revisions%ROWTYPE;
    v_v4_thread app.v4_workflow_threads%ROWTYPE;
    v_v4_owned boolean := false;
    v_scope_mode text;
    v_jur_ok boolean := true;
    v_disp_status text;
    v_work_status text;
    v_blocked_reason text := NULL;
    v_dispatch_idem text;
    v_job_id uuid := NULL;
    v_work_id uuid := NULL;
BEGIN
    -- Serialize concurrent V4 intake + classification dispatch on the canonical grievance row.
    SELECT * INTO v_g
    FROM app.grievances
    WHERE id = p_grievance_id
    FOR UPDATE;

    IF NOT FOUND THEN
        RAISE EXCEPTION 'Grievance % not found.', p_grievance_id USING ERRCODE = 'P0002';
    END IF;

    SELECT * INTO v_agent
    FROM app.department_agents da
    WHERE da.department_id = p_target_department_id;

    -- Check explicit V4 ownership (INCLUDING intake_submitted!)
    SELECT * INTO v_v4_thread
    FROM app.v4_workflow_threads vt
    WHERE vt.grievance_id = p_grievance_id
      AND vt.status IN ('READY', 'RUNNING', 'WAITING', 'COMPLETED')
    LIMIT 1;
    v_v4_owned := FOUND;

    v_dispatch_idem := format(
        'dept-dispatch:%s:%s:v%s',
        p_grievance_id::text,
        p_target_department_id::text,
        v_g.version::text
    );

    IF v_v4_owned THEN
        v_disp_status := 'MANAGED_BY_V4_WORKFLOW';
        v_work_status := 'HANDLED';
        v_blocked_reason := NULL;

        -- Atomically cancel any stale PENDING/FAILED competing legacy initial job.
        -- Never alter COMPLETED, DEAD_LETTER, or actively LEASED records.
        UPDATE app.workflow_jobs wj
        SET status = 'CANCELLED',
            lease_owner = NULL,
            lease_until = NULL,
            last_error_code = 'MANAGED_BY_V4_WORKFLOW',
            cancelled_at = COALESCE(wj.cancelled_at, now()),
            cancel_reason = COALESCE(
                wj.cancel_reason,
                'Superseded atomically at dispatch by V4 durable workflow thread.'
            ),
            updated_at = now()
        WHERE wj.grievance_id = p_grievance_id
          AND wj.job_type = 'department_employee_handle_grievance'
          AND wj.idempotency_key LIKE 'dept-dispatch:%'
          AND wj.status IN ('PENDING', 'FAILED');

        -- Keep a durable HANDLED work_item linkage for audit/visibility without any runnable job.
        INSERT INTO app.department_ai_work_items (
            grievance_id, triage_run_id, department_id, department_agent_id,
            pinned_revision_id, workflow_run_id, workflow_job_id,
            jurisdiction_id, priority, status, blocked_reason, safe_summary, idempotency_key
        )
        VALUES (
            p_grievance_id,
            p_triage_run_id,
            p_target_department_id,
            v_agent.id,
            v_agent.active_published_revision_id,
            p_workflow_run_id,
            NULL,
            v_g.jurisdiction_id,
            v_g.priority,
            'HANDLED',
            NULL,
            format(
                'Grievance %s managed by V4 durable workflow (%s); legacy initial turn skipped.',
                v_g.tracking_ref,
                COALESCE(v_v4_thread.checkpoint_cursor, v_v4_thread.status)
            ),
            v_dispatch_idem
        )
        ON CONFLICT (idempotency_key) DO UPDATE
            SET triage_run_id = EXCLUDED.triage_run_id,
                department_agent_id = COALESCE(EXCLUDED.department_agent_id, app.department_ai_work_items.department_agent_id),
                pinned_revision_id = COALESCE(EXCLUDED.pinned_revision_id, app.department_ai_work_items.pinned_revision_id),
                status = CASE
                    WHEN app.department_ai_work_items.status IN ('COMPLETED', 'FAILED', 'WAITING_FOR_REVIEW', 'ACKNOWLEDGED_BY_STAFF')
                        THEN app.department_ai_work_items.status
                    ELSE 'HANDLED'
                END,
                updated_at = now()
        RETURNING id INTO v_work_id;

        INSERT INTO app.execution_events (
            workflow_run_id, grievance_id, event_type, actor_kind, actor_id, correlation_id, safe_payload
        )
        VALUES (
            p_workflow_run_id,
            p_grievance_id,
            'department_ai.dispatch_skipped_v4_owned',
            'system',
            COALESCE(v_agent.id::text, p_target_department_id::text),
            p_correlation_id,
            jsonb_strip_nulls(jsonb_build_object(
                'triage_run_id', p_triage_run_id,
                'department_id', p_target_department_id,
                'department_agent_id', v_agent.id,
                'pinned_revision_id', v_agent.active_published_revision_id,
                'work_item_id', v_work_id,
                'dispatch_status', v_disp_status,
                'v4_thread_id', v_v4_thread.id,
                'v4_cursor', v_v4_thread.checkpoint_cursor,
                'v4_status', v_v4_thread.status
            ))
        );

        RETURN QUERY SELECT v_disp_status, v_agent.id, v_agent.active_published_revision_id, v_work_id, NULL::uuid;
        RETURN;
    END IF;

    -- Legacy-only path (no V4 durable workflow thread exists for this grievance)
    IF v_agent.id IS NULL THEN
        v_disp_status := 'EMPLOYEE_MISSING';
        v_work_status := 'BLOCKED_EMPLOYEE_UNAVAILABLE';
        v_blocked_reason := 'No AI employee has been configured for the responsible department.';
    ELSIF v_agent.active_published_revision_id IS NULL THEN
        v_disp_status := 'EMPLOYEE_UNPUBLISHED';
        v_work_status := 'BLOCKED_EMPLOYEE_UNAVAILABLE';
        v_blocked_reason := 'Department AI employee draft has not been published yet.';
    ELSIF v_agent.status <> 'active' THEN
        v_disp_status := 'EMPLOYEE_PAUSED';
        v_work_status := 'BLOCKED_EMPLOYEE_UNAVAILABLE';
        v_blocked_reason := format('Department AI employee is currently %s.', v_agent.status);
    ELSE
        SELECT * INTO v_rev
        FROM app.department_agent_revisions rev
        WHERE rev.id = v_agent.active_published_revision_id;

        v_scope_mode := COALESCE(v_rev.config_snapshot->>'scope_mode', 'department_all');
        IF v_scope_mode = 'selected_jurisdictions' AND v_g.jurisdiction_id IS NOT NULL THEN
            SELECT EXISTS (
                SELECT 1
                FROM jsonb_array_elements_text(
                    COALESCE(v_rev.config_snapshot->'jurisdiction_ids', '[]'::jsonb)
                ) AS jid(val)
                WHERE jid.val = v_g.jurisdiction_id::text
            ) INTO v_jur_ok;
        END IF;

        IF NOT v_jur_ok THEN
            v_disp_status := 'EMPLOYEE_SCOPE_MISMATCH';
            v_work_status := 'BLOCKED_EMPLOYEE_UNAVAILABLE';
            v_blocked_reason := 'Published department AI employee scope excludes this jurisdiction.';
        ELSE
            v_disp_status := 'DISPATCHED_TO_EMPLOYEE';
            v_work_status := 'QUEUED_FOR_EMPLOYEE';
        END IF;
    END IF;

    INSERT INTO app.workflow_jobs (
        job_type, grievance_id, workflow_run_id, idempotency_key,
        status, attempt_count, last_error_code
    )
    VALUES (
        'department_employee_handle_grievance',
        p_grievance_id,
        p_workflow_run_id,
        v_dispatch_idem,
        CASE WHEN v_disp_status = 'DISPATCHED_TO_EMPLOYEE' THEN 'PENDING' ELSE 'FAILED' END,
        1,
        CASE WHEN v_disp_status = 'DISPATCHED_TO_EMPLOYEE' THEN NULL ELSE v_disp_status END
    )
    ON CONFLICT (idempotency_key) DO UPDATE
        SET status = EXCLUDED.status,
            last_error_code = EXCLUDED.last_error_code,
            attempt_count = app.workflow_jobs.attempt_count + 1,
            updated_at = now()
    RETURNING id INTO v_job_id;

    INSERT INTO app.department_ai_work_items (
        grievance_id, triage_run_id, department_id, department_agent_id,
        pinned_revision_id, workflow_run_id, workflow_job_id,
        jurisdiction_id, priority, status, blocked_reason, safe_summary, idempotency_key
    )
    VALUES (
        p_grievance_id,
        p_triage_run_id,
        p_target_department_id,
        v_agent.id,
        v_agent.active_published_revision_id,
        p_workflow_run_id,
        v_job_id,
        v_g.jurisdiction_id,
        v_g.priority,
        v_work_status,
        v_blocked_reason,
        format('Grievance %s routed to department workflow (%s).', v_g.tracking_ref, v_g.priority),
        v_dispatch_idem
    )
    ON CONFLICT (idempotency_key) DO UPDATE
        SET triage_run_id = EXCLUDED.triage_run_id,
            department_agent_id = EXCLUDED.department_agent_id,
            pinned_revision_id = EXCLUDED.pinned_revision_id,
            status = EXCLUDED.status,
            blocked_reason = EXCLUDED.blocked_reason,
            updated_at = now()
    RETURNING id INTO v_work_id;

    INSERT INTO app.execution_events (
        workflow_run_id, grievance_id, event_type, actor_kind, actor_id, correlation_id, safe_payload
    )
    VALUES (
        p_workflow_run_id,
        p_grievance_id,
        CASE WHEN v_disp_status = 'DISPATCHED_TO_EMPLOYEE'
             THEN 'department_ai.work_dispatched'
             ELSE 'department_ai.dispatch_blocked'
        END,
        'agent',
        COALESCE(v_agent.id::text, p_target_department_id::text),
        p_correlation_id,
        jsonb_strip_nulls(jsonb_build_object(
            'triage_run_id', p_triage_run_id,
            'department_id', p_target_department_id,
            'department_agent_id', v_agent.id,
            'pinned_revision_id', v_agent.active_published_revision_id,
            'work_item_id', v_work_id,
            'dispatch_status', v_disp_status,
            'blocked_reason', v_blocked_reason
        ))
    );

    RETURN QUERY SELECT v_disp_status, v_agent.id, v_agent.active_published_revision_id, v_work_id, v_job_id;
END;
$function$;

-- Also ensure atomic V4 enqueue cancels any stale PENDING/FAILED legacy initial dispatch job
-- if the legacy job somehow raced ahead of V4 thread creation.
CREATE OR REPLACE FUNCTION app.reconcile_legacy_dispatch_for_v4_thread()
RETURNS trigger
LANGUAGE plpgsql
SECURITY DEFINER
SET search_path TO ''
AS $function$
BEGIN
    IF NEW.grievance_id IS NOT NULL
       AND NEW.status IN ('READY', 'RUNNING', 'WAITING', 'COMPLETED') THEN
        UPDATE app.workflow_jobs wj
        SET status = 'CANCELLED',
            lease_owner = NULL,
            lease_until = NULL,
            last_error_code = 'MANAGED_BY_V4_WORKFLOW',
            cancelled_at = COALESCE(wj.cancelled_at, now()),
            cancel_reason = COALESCE(
                wj.cancel_reason,
                'Superseded atomically upon V4 workflow thread registration.'
            ),
            updated_at = now()
        WHERE wj.grievance_id = NEW.grievance_id
          AND wj.job_type = 'department_employee_handle_grievance'
          AND wj.idempotency_key LIKE 'dept-dispatch:%'
          AND wj.status IN ('PENDING', 'FAILED');

        UPDATE app.department_ai_work_items wi
        SET status = 'HANDLED',
            error_code = COALESCE(wi.error_code, 'MANAGED_BY_V4_WORKFLOW'),
            error_detail = COALESCE(
                wi.error_detail,
                'Superseded atomically upon V4 workflow thread registration.'
            ),
            updated_at = now()
        WHERE wi.grievance_id = NEW.grievance_id
          AND wi.idempotency_key LIKE 'dept-dispatch:%'
          AND wi.status = 'QUEUED_FOR_EMPLOYEE';
    END IF;
    RETURN NEW;
END;
$function$;

DROP TRIGGER IF EXISTS trg_v4_thread_cancel_legacy_dispatch ON app.v4_workflow_threads;
CREATE TRIGGER trg_v4_thread_cancel_legacy_dispatch
    AFTER INSERT ON app.v4_workflow_threads
    FOR EACH ROW
    EXECUTE FUNCTION app.reconcile_legacy_dispatch_for_v4_thread();
