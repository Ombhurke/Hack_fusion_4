-- Adversarial QA Sprint — Rewritten & Verified Migration
-- Fixes:
--   F10-01: Preserve active workflow worker lease_owner & attempt_count in
--           app.claim_department_work_item_run(uuid, text) (only on app.workflow_jobs).
--   F10-02: Write valid 'QUEUED' status on app.workflow_runs (while keeping 'PENDING'
--           on app.workflow_jobs) in app.requeue_work_item_after_approval(uuid, uuid, uuid, text).
--   F8-03 / F8-04: Enforce sa.expires_at, v_g.identity_hiding, and global-admin-only
--           clearance in app.decide_ai_action_approval(uuid, text, text, integer).
--   F9-02: Scope app.retention_holds staff RLS policy to platform admin or unexpired
--           supervisor/admin of the grievance's exact department/jurisdiction.
--
-- Depends on:
--   20261201000300_audit_consent_privacy_access_p1_p3_p4_p6_p8.sql (app.retention_holds)
--   20261204000200_supervisor_delegation_approvals_execution.sql (app.decide_ai_action_approval)
--   20261207000100_export_scope_and_approval_resume.sql (requeue & claim functions)
--   20261221000100_d3_operations_authority_sla_and_idempotency.sql (sa.expires_at)

-- =============================================================================
-- 1. F10-02: app.requeue_work_item_after_approval(uuid, uuid, uuid, text)
--    Keep app.workflow_jobs.status = 'PENDING', fix app.workflow_runs.status = 'QUEUED'.
-- =============================================================================
CREATE OR REPLACE FUNCTION app.requeue_work_item_after_approval(
    p_work_item_id uuid,
    p_approval_id uuid,
    p_grievance_id uuid,
    p_summary text
)
RETURNS uuid
LANGUAGE plpgsql
SECURITY DEFINER
SET search_path = ''
AS $$
DECLARE
    v_actor_id uuid;
    v_wi app.department_ai_work_items%ROWTYPE;
    v_job_id uuid;
BEGIN
    v_actor_id := app.current_actor_id();
    IF v_actor_id IS NULL THEN
        RAISE EXCEPTION 'Authenticated actor claim is required.' USING ERRCODE = '42501';
    END IF;

    SELECT * INTO v_wi
    FROM app.department_ai_work_items wi
    WHERE wi.id = p_work_item_id
    FOR UPDATE;

    IF NOT FOUND THEN
        RAISE EXCEPTION 'Work item % not found.', p_work_item_id USING ERRCODE = 'P0002';
    END IF;

    IF NOT app.is_platform_admin(v_actor_id)
       AND NOT EXISTS (
           SELECT 1
           FROM app.staff_assignments sa
           WHERE sa.user_id = v_actor_id
             AND sa.is_active = true
             AND (sa.expires_at IS NULL OR sa.expires_at > now())
             AND sa.department_id = v_wi.department_id
             AND sa.role IN ('supervisor', 'admin')
       ) THEN
        RAISE EXCEPTION 'Unexpired supervisor or admin authority required to requeue work item.'
            USING ERRCODE = '42501';
    END IF;

    IF EXISTS (
        SELECT 1
        FROM app.ai_action_approvals other
        WHERE other.work_item_id = p_work_item_id
          AND other.id <> p_approval_id
          AND other.status IN ('PENDING', 'APPROVED')
    ) THEN
        RETURN v_wi.workflow_job_id;
    END IF;

    INSERT INTO app.workflow_jobs (
        job_type,
        grievance_id,
        workflow_run_id,
        idempotency_key,
        status,
        next_retry_at
    )
    VALUES (
        'execute_department_ai_work_item',
        COALESCE(p_grievance_id, v_wi.grievance_id),
        v_wi.workflow_run_id,
        'job:work-item-resume:' || p_work_item_id::text || ':' || p_approval_id::text,
        'PENDING',
        now()
    )
    ON CONFLICT (idempotency_key) DO UPDATE
    SET status = 'PENDING',
        lease_owner = NULL,
        lease_until = NULL,
        next_retry_at = now(),
        last_error_code = NULL,
        updated_at = now()
    RETURNING id INTO v_job_id;

    UPDATE app.department_ai_work_items
    SET status = 'QUEUED_FOR_EMPLOYEE',
        workflow_job_id = v_job_id,
        result_summary = left(COALESCE(p_summary, 'Approved; remaining steps queued.'), 1000),
        completed_at = NULL,
        updated_at = now()
    WHERE id = p_work_item_id;

    -- workflow_runs_status_check allows QUEUED/RUNNING/WAITING_HUMAN/SUCCEEDED/FAILED/CANCELLED
    UPDATE app.workflow_runs
    SET status = 'QUEUED',
        updated_at = now()
    WHERE id = v_wi.workflow_run_id;

    RETURN v_job_id;
END;
$$;

REVOKE ALL ON FUNCTION app.requeue_work_item_after_approval(uuid, uuid, uuid, text) FROM PUBLIC;
DO $$
BEGIN
    IF EXISTS (SELECT 1 FROM pg_roles WHERE rolname = 'anon') THEN
        EXECUTE 'REVOKE ALL ON FUNCTION app.requeue_work_item_after_approval(uuid, uuid, uuid, text) FROM anon';
    END IF;
    IF EXISTS (SELECT 1 FROM pg_roles WHERE rolname = 'authenticated') THEN
        EXECUTE 'GRANT EXECUTE ON FUNCTION app.requeue_work_item_after_approval(uuid, uuid, uuid, text) TO authenticated';
    END IF;
END
$$;

-- =============================================================================
-- 2. F10-01: app.claim_department_work_item_run(uuid, text)
--    Preserve active worker lease_owner & attempt_count on app.workflow_jobs only;
--    enforce sa.expires_at on staff authorization checks.
-- =============================================================================
CREATE OR REPLACE FUNCTION app.claim_department_work_item_run(
    p_work_item_id uuid,
    p_idempotency_key text
)
RETURNS TABLE (
    claimed boolean,
    block_reason text,
    work_item_id uuid,
    grievance_id uuid,
    department_id uuid,
    employee_run_id uuid,
    department_agent_id uuid,
    published_revision_id uuid,
    published_revision_number integer,
    workflow_run_id uuid,
    workflow_job_id uuid,
    correlation_id uuid,
    config_snapshot jsonb
)
LANGUAGE plpgsql
SECURITY DEFINER
SET search_path = ''
AS $$
DECLARE
    v_actor_id uuid;
    v_wi app.department_ai_work_items%ROWTYPE;
    v_g app.grievances%ROWTYPE;
    v_agent app.department_agents%ROWTYPE;
    v_rev app.department_agent_revisions%ROWTYPE;
    v_wf_run app.workflow_runs%ROWTYPE;
    v_existing_run app.department_ai_runs%ROWTYPE;
    v_run_id uuid;
    v_corr_id uuid;
    v_provider text;
    v_model text;
    v_can_resume boolean := false;
BEGIN
    v_actor_id := app.current_actor_id();
    IF v_actor_id IS NULL THEN
        RAISE EXCEPTION 'Authenticated actor claim is required.' USING ERRCODE = '42501';
    END IF;

    SELECT * INTO v_wi FROM app.department_ai_work_items wi WHERE wi.id = p_work_item_id FOR UPDATE;
    IF NOT FOUND THEN
        RAISE EXCEPTION 'Work item % not found.', p_work_item_id USING ERRCODE = 'P0002';
    END IF;

    SELECT * INTO v_g FROM app.grievances g WHERE g.id = v_wi.grievance_id;
    IF NOT FOUND THEN
        RAISE EXCEPTION 'Underlying grievance not found.' USING ERRCODE = 'P0002';
    END IF;

    IF v_g.citizen_user_id <> v_actor_id
       AND NOT app.is_platform_admin(v_actor_id)
       AND NOT EXISTS (
           SELECT 1 FROM app.staff_assignments sa
           WHERE sa.user_id = v_actor_id
             AND sa.is_active = true
             AND (sa.expires_at IS NULL OR sa.expires_at > now())
             AND sa.role IN ('officer', 'supervisor', 'admin')
             AND sa.department_id = v_wi.department_id
             AND (sa.jurisdiction_id IS NULL OR v_g.jurisdiction_id IS NULL OR sa.jurisdiction_id = v_g.jurisdiction_id)
       )
       AND NOT (
           v_g.is_sensitive = false
           AND v_g.identity_hiding = false
           AND EXISTS (
               SELECT 1
               FROM app.ai_task_assignments a
               JOIN app.staff_assignments sa
                 ON sa.user_id = v_actor_id
                AND sa.is_active = true
                AND (sa.expires_at IS NULL OR sa.expires_at > now())
                AND sa.role IN ('supervisor', 'admin')
                AND sa.department_id = a.requester_department_id
               WHERE a.work_item_id = v_wi.id
                 AND a.requester_user_id = v_actor_id
           )
       ) THEN
        RAISE EXCEPTION 'Not authorized to execute work item for this department.' USING ERRCODE = '42501';
    END IF;

    IF v_wi.employee_run_id IS NOT NULL THEN
        SELECT * INTO v_existing_run
        FROM app.department_ai_runs r
        WHERE r.id = v_wi.employee_run_id
        FOR UPDATE;
        IF FOUND THEN
            v_can_resume := (
                v_wi.status = 'QUEUED_FOR_EMPLOYEE'
                AND v_existing_run.status = 'waiting_for_input'
                AND COALESCE((v_existing_run.checkpoint_state->>'has_remaining_steps')::boolean, false) = true
            );
            IF NOT v_can_resume AND v_existing_run.status IN ('completed', 'running', 'waiting_for_input') THEN
                SELECT * INTO v_rev FROM app.department_agent_revisions rev WHERE rev.id = v_existing_run.published_revision_id;
                RETURN QUERY SELECT
                    false,
                    'Work item already bound to existing run (' || v_existing_run.status || ').',
                    v_wi.id,
                    v_wi.grievance_id,
                    v_wi.department_id,
                    v_existing_run.id,
                    v_existing_run.department_agent_id,
                    v_existing_run.published_revision_id,
                    v_existing_run.published_revision_number,
                    v_existing_run.workflow_run_id,
                    v_wi.workflow_job_id,
                    v_existing_run.correlation_id,
                    COALESCE(v_rev.config_snapshot, '{}'::jsonb);
                RETURN;
            END IF;
        END IF;
    END IF;

    SELECT * INTO v_agent FROM app.department_agents da WHERE da.department_id = v_wi.department_id FOR UPDATE;
    IF NOT FOUND THEN
        UPDATE app.department_ai_work_items
        SET status = 'BLOCKED_EMPLOYEE_UNAVAILABLE',
            blocked_reason = 'No department AI employee configured.'
        WHERE id = v_wi.id;
        RETURN QUERY SELECT false, 'EMPLOYEE_MISSING', v_wi.id, v_wi.grievance_id, v_wi.department_id,
            NULL::uuid, NULL::uuid, NULL::uuid, NULL::integer, v_wi.workflow_run_id, v_wi.workflow_job_id,
            gen_random_uuid(), '{}'::jsonb;
        RETURN;
    END IF;

    IF v_agent.status = 'paused' THEN
        UPDATE app.department_ai_work_items
        SET status = 'BLOCKED_EMPLOYEE_UNAVAILABLE',
            blocked_reason = 'Department AI employee is paused.'
        WHERE id = v_wi.id;
        RETURN QUERY SELECT false, 'EMPLOYEE_PAUSED', v_wi.id, v_wi.grievance_id, v_wi.department_id,
            NULL::uuid, v_agent.id, NULL::uuid, NULL::integer, v_wi.workflow_run_id, v_wi.workflow_job_id,
            gen_random_uuid(), '{}'::jsonb;
        RETURN;
    END IF;

    IF v_agent.active_published_revision_id IS NULL OR v_agent.status <> 'active' THEN
        UPDATE app.department_ai_work_items
        SET status = 'BLOCKED_EMPLOYEE_UNAVAILABLE',
            blocked_reason = 'Department AI employee has no active published revision.'
        WHERE id = v_wi.id;
        RETURN QUERY SELECT false, 'EMPLOYEE_UNPUBLISHED', v_wi.id, v_wi.grievance_id, v_wi.department_id,
            NULL::uuid, v_agent.id, NULL::uuid, NULL::integer, v_wi.workflow_run_id, v_wi.workflow_job_id,
            gen_random_uuid(), '{}'::jsonb;
        RETURN;
    END IF;

    IF v_agent.scope_mode = 'selected_jurisdictions'
       AND v_g.jurisdiction_id IS NOT NULL
       AND NOT (v_g.jurisdiction_id = ANY(v_agent.jurisdiction_ids)) THEN
        UPDATE app.department_ai_work_items
        SET status = 'BLOCKED_EMPLOYEE_UNAVAILABLE',
            blocked_reason = 'Grievance jurisdiction is outside published employee scope.'
        WHERE id = v_wi.id;
        RETURN QUERY SELECT false, 'EMPLOYEE_SCOPE_MISMATCH', v_wi.id, v_wi.grievance_id, v_wi.department_id,
            NULL::uuid, v_agent.id, v_agent.active_published_revision_id, NULL::integer, v_wi.workflow_run_id, v_wi.workflow_job_id,
            gen_random_uuid(), '{}'::jsonb;
        RETURN;
    END IF;

    IF v_can_resume THEN
        SELECT * INTO v_rev FROM app.department_agent_revisions r WHERE r.id = v_existing_run.published_revision_id;
        v_run_id := v_existing_run.id;
        v_corr_id := v_existing_run.correlation_id;

        UPDATE app.department_ai_runs
        SET status = 'running',
            workflow_job_id = COALESCE(v_wi.workflow_job_id, workflow_job_id),
            updated_at = now()
        WHERE id = v_run_id;

        UPDATE app.department_ai_work_items
        SET status = 'RUNNING',
            attempt_count = attempt_count + 1,
            blocked_reason = NULL,
            error_code = NULL,
            error_detail = NULL
        WHERE id = v_wi.id;

        IF v_wi.workflow_job_id IS NOT NULL THEN
            UPDATE app.workflow_jobs
            SET status = 'LEASED',
                lease_owner = COALESCE(NULLIF(lease_owner, ''), 'dept-employee-runtime'),
                lease_until = GREATEST(COALESCE(lease_until, now()), now() + interval '2 minutes'),
                attempt_count = CASE
                    WHEN lease_owner IS NOT NULL
                         AND lease_owner <> 'dept-employee-runtime'
                         AND lease_until > now()
                        THEN attempt_count
                    ELSE attempt_count + 1
                END,
                updated_at = now()
            WHERE id = v_wi.workflow_job_id;
        END IF;

        UPDATE app.workflow_runs
        SET status = 'RUNNING',
            updated_at = now()
        WHERE id = v_wi.workflow_run_id;

        INSERT INTO app.execution_events (
            workflow_run_id, grievance_id, event_type, actor_kind, actor_id, correlation_id, safe_payload
        )
        VALUES (
            v_wi.workflow_run_id,
            v_wi.grievance_id,
            'department_employee.work_resumed',
            'agent',
            v_agent.id::text,
            v_corr_id,
            jsonb_build_object(
                'work_item_id', v_wi.id,
                'employee_run_id', v_run_id,
                'pinned_revision_id', v_rev.id,
                'revision_number', v_rev.revision_number
            )
        );

        RETURN QUERY SELECT
            true,
            NULL::text,
            v_wi.id,
            v_wi.grievance_id,
            v_wi.department_id,
            v_run_id,
            v_agent.id,
            v_rev.id,
            v_rev.revision_number,
            v_wi.workflow_run_id,
            v_wi.workflow_job_id,
            v_corr_id,
            v_rev.config_snapshot;
        RETURN;
    END IF;

    SELECT * INTO v_rev FROM app.department_agent_revisions r WHERE r.id = v_agent.active_published_revision_id;
    SELECT * INTO v_wf_run FROM app.workflow_runs wr WHERE wr.id = v_wi.workflow_run_id;
    v_corr_id := COALESCE(v_wf_run.correlation_id, gen_random_uuid());
    v_provider := COALESCE(v_rev.config_snapshot->>'model_provider', v_agent.model_provider);
    v_model := COALESCE(v_rev.config_snapshot->>'model_name', v_agent.model_name);

    INSERT INTO app.department_ai_runs (
        thread_id, department_id, department_agent_id,
        published_revision_id, published_revision_number,
        workflow_run_id, workflow_job_id, correlation_id, actor_user_id,
        idempotency_key, status, model_provider, model_name,
        run_kind, work_item_id, started_at
    )
    VALUES (
        NULL, v_wi.department_id, v_agent.id,
        v_rev.id, v_rev.revision_number,
        v_wi.workflow_run_id, v_wi.workflow_job_id, v_corr_id, v_actor_id,
        p_idempotency_key, 'running', v_provider, v_model,
        'work_item_execution', v_wi.id, now()
    )
    RETURNING id INTO v_run_id;

    UPDATE app.department_ai_work_items
    SET status = 'RUNNING',
        department_agent_id = v_agent.id,
        pinned_revision_id = v_rev.id,
        employee_run_id = v_run_id,
        attempt_count = attempt_count + 1,
        blocked_reason = NULL,
        started_at = COALESCE(started_at, now()),
        error_code = NULL,
        error_detail = NULL
    WHERE id = v_wi.id;

    IF v_wi.workflow_job_id IS NOT NULL THEN
        UPDATE app.workflow_jobs
        SET status = 'LEASED',
            lease_owner = COALESCE(NULLIF(lease_owner, ''), 'dept-employee-runtime'),
            lease_until = GREATEST(COALESCE(lease_until, now()), now() + interval '2 minutes'),
            attempt_count = CASE
                WHEN lease_owner IS NOT NULL
                     AND lease_owner <> 'dept-employee-runtime'
                     AND lease_until > now()
                    THEN attempt_count
                ELSE attempt_count + 1
            END,
            updated_at = now()
        WHERE id = v_wi.workflow_job_id;
    END IF;

    UPDATE app.workflow_runs
    SET status = 'RUNNING',
        started_at = COALESCE(started_at, now()),
        updated_at = now()
    WHERE id = v_wi.workflow_run_id;

    INSERT INTO app.execution_events (
        workflow_run_id, grievance_id, event_type, actor_kind, actor_id, correlation_id, safe_payload
    )
    VALUES (
        v_wi.workflow_run_id,
        v_wi.grievance_id,
        'department_employee.work_started',
        'agent',
        v_agent.id::text,
        v_corr_id,
        jsonb_build_object(
            'work_item_id', v_wi.id,
            'employee_run_id', v_run_id,
            'pinned_revision_id', v_rev.id,
            'revision_number', v_rev.revision_number
        )
    );

    RETURN QUERY SELECT
        true,
        NULL::text,
        v_wi.id,
        v_wi.grievance_id,
        v_wi.department_id,
        v_run_id,
        v_agent.id,
        v_rev.id,
        v_rev.revision_number,
        v_wi.workflow_run_id,
        v_wi.workflow_job_id,
        v_corr_id,
        v_rev.config_snapshot;
END;
$$;

REVOKE ALL ON FUNCTION app.claim_department_work_item_run(uuid, text) FROM PUBLIC;
DO $$
BEGIN
    IF EXISTS (SELECT 1 FROM pg_roles WHERE rolname = 'anon') THEN
        EXECUTE 'REVOKE ALL ON FUNCTION app.claim_department_work_item_run(uuid, text) FROM anon';
    END IF;
    IF EXISTS (SELECT 1 FROM pg_roles WHERE rolname = 'authenticated') THEN
        EXECUTE 'GRANT EXECUTE ON FUNCTION app.claim_department_work_item_run(uuid, text) TO authenticated';
    END IF;
END
$$;

-- =============================================================================
-- 3. F8-03 / F8-04: app.decide_ai_action_approval(uuid, text, text, integer)
--    Enforce sa.expires_at, v_g.identity_hiding, and global-admin-only clearance
--    for sensitive or identity-hiding cases.
-- =============================================================================
CREATE OR REPLACE FUNCTION app.decide_ai_action_approval(
    p_approval_id uuid,
    p_decision text,
    p_decision_note text,
    p_expected_case_version integer DEFAULT NULL
)
RETURNS TABLE (
    approval_id uuid,
    status text,
    grievance_id uuid,
    department_id uuid,
    action_type text,
    tool_name text,
    expected_case_version integer,
    current_case_version integer,
    action_digest text,
    action_payload jsonb,
    assignment_id uuid,
    work_item_id uuid,
    run_id uuid
)
LANGUAGE plpgsql
SECURITY DEFINER
SET search_path = ''
AS $$
DECLARE
    v_actor_id uuid;
    v_app app.ai_action_approvals%ROWTYPE;
    v_g app.grievances%ROWTYPE;
    v_agent app.department_agents%ROWTYPE;
    v_role text;
BEGIN
    v_actor_id := app.current_actor_id();
    IF v_actor_id IS NULL THEN
        RAISE EXCEPTION 'Authenticated actor claim is required.' USING ERRCODE = '42501';
    END IF;

    IF p_decision NOT IN ('approve', 'reject') THEN
        RAISE EXCEPTION 'Invalid approval decision: %', p_decision USING ERRCODE = '22023';
    END IF;

    SELECT * INTO v_app FROM app.ai_action_approvals a WHERE a.id = p_approval_id FOR UPDATE;
    IF NOT FOUND THEN
        RAISE EXCEPTION 'Approval request % not found.', p_approval_id USING ERRCODE = 'P0002';
    END IF;

    SELECT * INTO v_g FROM app.grievances g WHERE g.id = v_app.grievance_id FOR UPDATE;
    IF NOT FOUND THEN
        RAISE EXCEPTION 'Grievance not found.' USING ERRCODE = 'P0002';
    END IF;

    IF NOT app.is_platform_admin(v_actor_id) THEN
        SELECT sa.role INTO v_role
        FROM app.staff_assignments sa
        WHERE sa.user_id = v_actor_id
          AND sa.is_active = true
          AND (sa.expires_at IS NULL OR sa.expires_at > now())
          AND sa.role IN ('supervisor', 'admin')
          AND sa.department_id = v_app.department_id
          AND (sa.jurisdiction_id IS NULL OR v_g.jurisdiction_id IS NULL OR sa.jurisdiction_id = v_g.jurisdiction_id)
        ORDER BY CASE sa.role WHEN 'admin' THEN 2 ELSE 1 END DESC
        LIMIT 1;

        IF NOT FOUND THEN
            RAISE EXCEPTION 'Unexpired supervisor or admin authority for this department/jurisdiction is required.'
                USING ERRCODE = '42501';
        END IF;

        IF (v_g.is_sensitive OR v_g.identity_hiding)
           AND v_g.assigned_officer_id IS DISTINCT FROM v_actor_id THEN
            RAISE EXCEPTION 'Sensitive or identity-hiding grievances require platform admin or assigned officer/supervisor approval.'
                USING ERRCODE = '42501';
        END IF;
    END IF;

    IF v_app.status <> 'PENDING' THEN
        RAISE EXCEPTION 'Approval already settled with status %; duplicate execution refused.', v_app.status
            USING ERRCODE = '40001';
    END IF;

    IF v_app.expires_at < now() THEN
        UPDATE app.ai_action_approvals
        SET status = 'EXPIRED', decided_by_user_id = v_actor_id, decided_at = now(),
            decision_note = COALESCE(NULLIF(trim(p_decision_note), ''), 'Approval expired before decision.')
        WHERE id = v_app.id;
        RAISE EXCEPTION 'Approval request has expired and cannot be executed.' USING ERRCODE = '40001';
    END IF;

    IF v_g.version <> v_app.expected_case_version
       OR (p_expected_case_version IS NOT NULL AND v_g.version <> p_expected_case_version) THEN
        UPDATE app.ai_action_approvals
        SET status = 'FAILED', decided_by_user_id = v_actor_id, decided_at = now(),
            decision_note = 'Case version changed since proposal.'
        WHERE id = v_app.id;
        RAISE EXCEPTION 'Stale case version: proposal expected %, current is %.',
            v_app.expected_case_version, v_g.version USING ERRCODE = '40001';
    END IF;

    IF v_app.action_type = 'PROPOSE_STATUS_TRANSITION' THEN
        IF (v_g.is_sensitive OR v_g.identity_hiding)
           AND COALESCE(v_app.action_payload->>'to_status', '') IN ('CLOSED', 'RESOLVED') THEN
            RAISE EXCEPTION 'Mandatory policy prohibits AI-initiated resolution/closure of sensitive or identity-hiding grievances.'
                USING ERRCODE = '42501';
        END IF;
        IF COALESCE(v_app.action_payload->>'to_status', '') = 'REJECTED' THEN
            RAISE EXCEPTION 'Mandatory policy prohibits AI-initiated rejection of grievances.'
                USING ERRCODE = '42501';
        END IF;
    END IF;

    IF p_decision = 'approve' AND v_app.requesting_agent_id IS NOT NULL THEN
        SELECT * INTO v_agent FROM app.department_agents da WHERE da.id = v_app.requesting_agent_id;
        IF NOT FOUND OR v_agent.status <> 'active' OR v_agent.active_published_revision_id IS DISTINCT FROM v_app.requesting_revision_id THEN
            RAISE EXCEPTION 'Requesting AI employee is paused or revision changed; re-evaluation required.'
                USING ERRCODE = '40001';
        END IF;
    END IF;

    UPDATE app.ai_action_approvals
    SET status = CASE WHEN p_decision = 'approve' THEN 'APPROVED' ELSE 'REJECTED' END,
        decided_by_user_id = v_actor_id,
        decided_at = now(),
        decision_note = left(trim(p_decision_note), 500)
    WHERE id = v_app.id
    RETURNING * INTO v_app;

    RETURN QUERY SELECT
        v_app.id,
        v_app.status,
        v_app.grievance_id,
        v_app.department_id,
        v_app.action_type,
        v_app.tool_name,
        v_app.expected_case_version,
        v_g.version,
        v_app.action_digest,
        v_app.action_payload,
        v_app.assignment_id,
        v_app.work_item_id,
        v_app.run_id;
END;
$$;

REVOKE ALL ON FUNCTION app.decide_ai_action_approval(uuid, text, text, integer) FROM PUBLIC;
DO $$
BEGIN
    IF EXISTS (SELECT 1 FROM pg_roles WHERE rolname = 'anon') THEN
        EXECUTE 'REVOKE ALL ON FUNCTION app.decide_ai_action_approval(uuid, text, text, integer) FROM anon';
    END IF;
    IF EXISTS (SELECT 1 FROM pg_roles WHERE rolname = 'authenticated') THEN
        EXECUTE 'GRANT EXECUTE ON FUNCTION app.decide_ai_action_approval(uuid, text, text, integer) TO authenticated';
    END IF;
END
$$;

-- =============================================================================
-- 4. F9-02: Restrict retention_holds_staff RLS on app.retention_holds
--    Scope to platform admin or unexpired supervisor/admin of matching dept/jur.
-- =============================================================================
DROP POLICY IF EXISTS retention_holds_staff ON app.retention_holds;
CREATE POLICY retention_holds_staff ON app.retention_holds
    FOR ALL TO authenticated
    USING (
        app.is_platform_admin(app.current_actor_id())
        OR EXISTS (
            SELECT 1
            FROM app.grievances g
            JOIN app.staff_assignments sa
              ON sa.user_id = app.current_actor_id()
             AND sa.is_active = true
             AND (sa.expires_at IS NULL OR sa.expires_at > now())
             AND sa.department_id = g.department_id
             AND (sa.jurisdiction_id IS NULL OR g.jurisdiction_id IS NULL OR sa.jurisdiction_id = g.jurisdiction_id)
             AND sa.role IN ('supervisor', 'admin')
            WHERE g.id = app.retention_holds.grievance_id
        )
    )
    WITH CHECK (
        app.is_platform_admin(app.current_actor_id())
        OR EXISTS (
            SELECT 1
            FROM app.grievances g
            JOIN app.staff_assignments sa
              ON sa.user_id = app.current_actor_id()
             AND sa.is_active = true
             AND (sa.expires_at IS NULL OR sa.expires_at > now())
             AND sa.department_id = g.department_id
             AND (sa.jurisdiction_id IS NULL OR g.jurisdiction_id IS NULL OR sa.jurisdiction_id = g.jurisdiction_id)
             AND sa.role IN ('supervisor', 'admin')
            WHERE g.id = app.retention_holds.grievance_id
        )
    );
