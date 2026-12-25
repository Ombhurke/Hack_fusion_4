-- Additive Frontend-First QA Stabilization Migration:
-- 1. Item 2: Add narrow SELECT-only RLS policy on app.department_ai_runs so active,
--    unexpired department staff can view their own department's autonomous
--    work_item_execution runs (NOT private officer_chat threads owned by other users).
-- 2. Item 4 & Item 8: Harden app.retry_grievance_employee_dispatch with:
--    - active unexpired staff_assignments check (expires_at IS NULL OR expires_at > now())
--    - refusal on terminal CLOSED/REJECTED grievances
--    - strict server-side idempotency when latest work item is already COMPLETED/HANDLED/RUNNING
--      or QUEUED_FOR_EMPLOYEE (returns existing state instead of duplicating dispatch/work).

DROP POLICY IF EXISTS dept_ai_runs_dept_work_item_select ON app.department_ai_runs;
CREATE POLICY dept_ai_runs_dept_work_item_select ON app.department_ai_runs
    FOR SELECT TO authenticated
    USING (
        run_kind = 'work_item_execution'
        AND work_item_id IS NOT NULL
        AND EXISTS (
            SELECT 1 FROM app.staff_assignments sa
            WHERE sa.user_id = app.current_actor_id()
              AND sa.is_active = true
              AND (sa.expires_at IS NULL OR sa.expires_at > now())
              AND sa.role IN ('officer', 'supervisor', 'admin')
              AND sa.department_id = department_ai_runs.department_id
        )
    );

CREATE OR REPLACE FUNCTION app.retry_grievance_employee_dispatch(p_ref_or_id text)
RETURNS TABLE(
    grievance_id uuid,
    dispatch_status text,
    target_agent_id uuid,
    target_revision_id uuid,
    work_item_id uuid
)
LANGUAGE plpgsql
SECURITY DEFINER
SET search_path TO ''
AS $function$
DECLARE
    v_actor_id uuid;
    v_g app.grievances%ROWTYPE;
    v_triage app.grievance_triage_runs%ROWTYPE;
    v_wi app.department_ai_work_items%ROWTYPE;
    v_disp RECORD;
    v_corr_id uuid := gen_random_uuid();
    v_wf_run_id uuid;
BEGIN
    v_actor_id := app.current_actor_id();
    IF v_actor_id IS NULL THEN
        RAISE EXCEPTION 'Authenticated actor claim is required.' USING ERRCODE = '42501';
    END IF;

    BEGIN
        SELECT * INTO v_g FROM app.grievances g WHERE g.id = p_ref_or_id::uuid FOR UPDATE;
    EXCEPTION WHEN invalid_text_representation THEN
        SELECT * INTO v_g
        FROM app.grievances g
        WHERE upper(g.tracking_ref) = upper(trim(p_ref_or_id))
        FOR UPDATE;
    END;
    IF NOT FOUND THEN
        RAISE EXCEPTION 'Grievance not found.' USING ERRCODE = 'P0002';
    END IF;

    IF NOT app.is_platform_admin(v_actor_id) AND NOT EXISTS (
        SELECT 1 FROM app.staff_assignments sa
        WHERE sa.user_id = v_actor_id
          AND sa.is_active = true
          AND (sa.expires_at IS NULL OR sa.expires_at > now())
          AND sa.role IN ('officer', 'supervisor', 'admin')
          AND sa.department_id = v_g.department_id
          AND (
              sa.jurisdiction_id IS NULL
              OR v_g.jurisdiction_id IS NULL
              OR sa.jurisdiction_id = v_g.jurisdiction_id
          )
    ) THEN
        RAISE EXCEPTION 'Not authorized to retry dispatch for this grievance.'
            USING ERRCODE = '42501';
    END IF;

    IF v_g.status IN ('CLOSED', 'REJECTED') THEN
        RAISE EXCEPTION 'Cannot retry dispatch for terminal grievance (%).', v_g.status
            USING ERRCODE = '22023';
    END IF;

    -- Server-side idempotency: never re-dispatch when an active or completed work item exists
    -- for the current department.
    SELECT * INTO v_wi
    FROM app.department_ai_work_items wi
    WHERE wi.grievance_id = v_g.id
      AND wi.department_id = v_g.department_id
      AND wi.status IN ('COMPLETED', 'HANDLED', 'RUNNING', 'QUEUED_FOR_EMPLOYEE', 'WAITING_FOR_REVIEW')
    ORDER BY wi.updated_at DESC
    LIMIT 1;
    IF FOUND THEN
        RETURN QUERY SELECT
            v_g.id,
            'DISPATCHED_TO_EMPLOYEE'::text,
            v_wi.department_agent_id,
            v_wi.pinned_revision_id,
            v_wi.id;
        RETURN;
    END IF;

    SELECT * INTO v_triage
    FROM app.grievance_triage_runs tr
    WHERE tr.grievance_id = v_g.id
    ORDER BY tr.created_at DESC
    LIMIT 1;

    v_wf_run_id := v_triage.workflow_run_id;
    IF v_wf_run_id IS NULL THEN
        INSERT INTO app.workflow_runs (
            grievance_id, workflow_name, status, correlation_id, started_at
        )
        VALUES (v_g.id, 'grievance_dispatch_retry', 'RUNNING', v_corr_id, now())
        RETURNING id INTO v_wf_run_id;
    END IF;

    SELECT * INTO v_disp
    FROM app.dispatch_grievance_to_department_employee_in_tx(
        v_g.id,
        v_triage.id,
        v_g.department_id,
        v_wf_run_id,
        v_corr_id,
        v_actor_id
    );

    IF v_triage.id IS NOT NULL THEN
        UPDATE app.grievance_triage_runs
        SET dispatch_status = v_disp.dispatch_status,
            target_department_agent_id = v_disp.target_agent_id,
            target_agent_revision_id = v_disp.target_revision_id,
            dispatched_work_item_id = v_disp.work_item_id,
            requires_human_review = CASE
                WHEN v_disp.dispatch_status = 'DISPATCHED_TO_EMPLOYEE'
                     AND NOT v_g.is_sensitive
                     AND v_triage.validation_outcome = 'VALIDATED' THEN false
                ELSE v_triage.requires_human_review
            END
        WHERE id = v_triage.id;
    END IF;

    RETURN QUERY SELECT
        v_g.id,
        v_disp.dispatch_status,
        v_disp.target_agent_id,
        v_disp.target_revision_id,
        v_disp.work_item_id;
END;
$function$;

REVOKE ALL ON FUNCTION app.retry_grievance_employee_dispatch(text) FROM PUBLIC, anon;
GRANT EXECUTE ON FUNCTION app.retry_grievance_employee_dispatch(text) TO authenticated;
