-- Additive Stabilization Migration:
-- 1. Updates app.record_grievance_triage_result to:
--    - Transition SUBMITTED or TRIAGE_PENDING -> ASSIGNED when classification is VALIDATED,
--      requires_human_review = false, and dispatch_status = 'DISPATCHED_TO_EMPLOYEE'.
--      Never auto-resolves or closes a grievance.
--    - Preserve worker lease fencing: do not double-increment workflow_jobs.attempt_count or
--      overwrite a LEASED job status while the background worker holds the lease.
--    - Never dispatch or mutate status on CLOSED or REJECTED grievances.
-- 2. Surgically reconciles ONLY the verified pre-existing inconsistent QA records:
--    - LS-2026-E6EFF340 (CLOSED): reconcile 2 stale DEAD_LETTER department_ai_turn runs
--      from 'running' -> 'failed' and cancel 1 obsolete PENDING classifier job.
--    - LS-2026-C5407787, LS-2026-DDB32EFA, LS-2026-81C801D9, LS-2026-FD3A8D61:
--      advance TRIAGE_PENDING -> ASSIGNED matching their VALIDATED + DISPATCHED triage
--      and COMPLETED department AI investigation (with explicit status history receipt).
-- Preserves all historical attempts, audit receipts, RLS, and role permissions.

CREATE OR REPLACE FUNCTION app.record_grievance_triage_result(
    p_grievance_id uuid,
    p_idempotency_key text,
    p_classification_status text,
    p_provider_name text,
    p_model_name text,
    p_prompt_version text,
    p_catalogue_version text,
    p_recommended_category_id text,
    p_recommended_subcategory text,
    p_recommended_department_id uuid,
    p_recommended_department_code text,
    p_recommended_jurisdiction_id uuid,
    p_recommended_jurisdiction_code text,
    p_recommended_priority text,
    p_confidence numeric,
    p_confidence_band text,
    p_rationale text,
    p_uncertainty_reasons jsonb,
    p_missing_details jsonb,
    p_validation_outcome text,
    p_validation_errors jsonb,
    p_requires_human_review boolean,
    p_review_reasons jsonb,
    p_eligible_for_dispatch boolean,
    p_error_code text DEFAULT NULL::text,
    p_error_detail text DEFAULT NULL::text
)
RETURNS TABLE(triage_run_id uuid, dispatch_status text, work_item_id uuid, deduplicated boolean)
LANGUAGE plpgsql
SECURITY DEFINER
SET search_path TO ''
AS $function$
DECLARE
    v_actor_id uuid;
    v_g app.grievances%ROWTYPE;
    v_existing app.grievance_triage_runs%ROWTYPE;
    v_wf_run_id uuid;
    v_wf_job_id uuid;
    v_corr_id uuid;
    v_triage_id uuid;
    v_disp RECORD;
    v_final_dispatch text := 'NOT_ELIGIBLE';
    v_agent_id uuid := NULL;
    v_rev_id uuid := NULL;
    v_work_id uuid := NULL;
    v_review_required boolean := p_requires_human_review;
    v_review_reasons jsonb := COALESCE(p_review_reasons, '[]'::jsonb);
    v_human_status text := 'NONE';
    v_policy_cat_id text;
BEGIN
    v_actor_id := app.current_actor_id();
    IF v_actor_id IS NULL THEN
        RAISE EXCEPTION 'Authenticated actor claim is required.' USING ERRCODE = '42501';
    END IF;

    SELECT * INTO v_g FROM app.grievances WHERE id = p_grievance_id FOR UPDATE;
    IF NOT FOUND THEN
        RAISE EXCEPTION 'Grievance % not found.', p_grievance_id USING ERRCODE = 'P0002';
    END IF;

    IF v_g.citizen_user_id <> v_actor_id
       AND NOT app.is_platform_admin(v_actor_id)
       AND NOT EXISTS (
           SELECT 1 FROM app.staff_assignments sa
           WHERE sa.user_id = v_actor_id
             AND sa.is_active = true
             AND sa.role IN ('officer', 'supervisor', 'admin')
             AND sa.department_id = v_g.department_id
       ) THEN
        RAISE EXCEPTION 'Not authorized to classify this grievance.' USING ERRCODE = '42501';
    END IF;

    SELECT * INTO v_existing
    FROM app.grievance_triage_runs tr
    WHERE tr.idempotency_key = p_idempotency_key;

    IF FOUND THEN
        RETURN QUERY SELECT
            v_existing.id, v_existing.dispatch_status, v_existing.dispatched_work_item_id, true;
        RETURN;
    END IF;

    -- Do not dispatch or mutate terminal grievances.
    IF v_g.status IN ('CLOSED', 'REJECTED') THEN
        RETURN QUERY SELECT NULL::uuid, 'NOT_ELIGIBLE'::text, NULL::uuid, true;
        RETURN;
    END IF;

    SELECT eq.workflow_run_id, eq.workflow_job_id, eq.correlation_id
    INTO v_wf_run_id, v_wf_job_id, v_corr_id
    FROM app.enqueue_grievance_classification_job(p_grievance_id, p_idempotency_key) eq;

    -- Authoritative policy checks always apply even if caller set p_requires_human_review false
    IF v_g.is_sensitive OR v_g.identity_hiding THEN
        v_review_required := true;
    END IF;

    v_policy_cat_id := COALESCE(
        CASE WHEN EXISTS (
            SELECT 1 FROM app.category_master c WHERE c.category_id = p_recommended_category_id
        ) THEN p_recommended_category_id ELSE NULL END,
        v_g.category_id
    );

    INSERT INTO app.grievance_triage_runs (
        grievance_id, grievance_version, workflow_run_id, workflow_job_id,
        correlation_id, idempotency_key, classification_status,
        provider_name, model_name, prompt_version, catalogue_version, policy_version,
        recommended_category_id, recommended_subcategory,
        recommended_department_id, recommended_department_code,
        recommended_jurisdiction_id, recommended_jurisdiction_code,
        recommended_priority, confidence, confidence_band, rationale,
        uncertainty_reasons, missing_details, validation_outcome, validation_errors,
        requires_human_review, review_reasons, dispatch_status, human_review_status,
        error_code, error_detail
    )
    VALUES (
        p_grievance_id, v_g.version, v_wf_run_id, v_wf_job_id,
        v_corr_id, p_idempotency_key, p_classification_status,
        p_provider_name, p_model_name, p_prompt_version, p_catalogue_version, 'CATEGORY_MASTER_V1',
        CASE WHEN EXISTS (
            SELECT 1 FROM app.category_master c WHERE c.category_id = p_recommended_category_id
        ) THEN p_recommended_category_id ELSE NULL END,
        p_recommended_subcategory,
        p_recommended_department_id, p_recommended_department_code,
        p_recommended_jurisdiction_id, p_recommended_jurisdiction_code,
        p_recommended_priority, p_confidence, p_confidence_band, left(COALESCE(p_rationale, ''), 1200),
        COALESCE(p_uncertainty_reasons, '[]'::jsonb), COALESCE(p_missing_details, '[]'::jsonb),
        p_validation_outcome, COALESCE(p_validation_errors, '[]'::jsonb),
        v_review_required, v_review_reasons, 'NOT_ELIGIBLE',
        CASE WHEN v_review_required THEN 'PENDING' ELSE 'NONE' END,
        p_error_code, left(p_error_detail, 600)
    )
    RETURNING id INTO v_triage_id;

    INSERT INTO app.ai_assessments (
        grievance_id, workflow_run_id, assessment_kind, provider_name, model_name,
        suggested_category_id, suggested_priority, confidence, provenance_refs,
        safe_summary, redaction_verified
    )
    VALUES (
        p_grievance_id,
        v_wf_run_id,
        'department_classification_v3',
        COALESCE(p_provider_name, 'unconfigured'),
        COALESCE(p_model_name, 'unknown'),
        CASE WHEN EXISTS (
            SELECT 1 FROM app.category_master c WHERE c.category_id = p_recommended_category_id
        ) THEN p_recommended_category_id ELSE NULL END,
        p_recommended_priority,
        p_confidence,
        jsonb_build_array(
            jsonb_build_object(
                'prompt_version', p_prompt_version,
                'catalogue_version', p_catalogue_version
            )
        ),
        left(COALESCE(p_rationale, p_validation_outcome), 500),
        true
    );

    INSERT INTO app.policy_decisions (
        grievance_id, category_id, policy_version,
        sensitive, identity_hiding, auto_resolution_allowed,
        requires_human_review, decision_outcome, decided_by_kind, reason_code
    )
    VALUES (
        p_grievance_id,
        v_policy_cat_id,
        'CATEGORY_MASTER_V1',
        v_g.is_sensitive,
        v_g.identity_hiding,
        v_g.auto_resolution_allowed,
        v_review_required,
        CASE WHEN p_classification_status = 'FAILED' THEN 'CLASSIFICATION_FAILED_HUMAN_REVIEW'
             WHEN v_review_required THEN 'ROUTED_TO_HUMAN_REVIEW'
             ELSE 'VALIDATED_FOR_DEPARTMENT_DISPATCH'
        END,
        'policy_engine',
        p_validation_outcome
    );

    IF p_eligible_for_dispatch AND NOT v_review_required AND p_recommended_department_id IS NOT NULL THEN
        SELECT * INTO v_disp
        FROM app.dispatch_grievance_to_department_employee_in_tx(
            p_grievance_id,
            v_triage_id,
            p_recommended_department_id,
            v_wf_run_id,
            v_corr_id,
            v_actor_id
        );
        v_final_dispatch := v_disp.dispatch_status;
        v_agent_id := v_disp.target_agent_id;
        v_rev_id := v_disp.target_revision_id;
        v_work_id := v_disp.work_item_id;

        IF v_final_dispatch <> 'DISPATCHED_TO_EMPLOYEE' THEN
            v_review_required := true;
            v_human_status := 'PENDING';
            v_review_reasons := v_review_reasons || jsonb_build_array(v_final_dispatch);
        END IF;
    ELSIF p_classification_status = 'FAILED' THEN
        v_final_dispatch := 'FAILED';
        v_human_status := 'PENDING';
    ELSE
        v_final_dispatch := 'NOT_ELIGIBLE';
        v_human_status := CASE WHEN v_review_required THEN 'PENDING' ELSE 'NONE' END;
    END IF;

    UPDATE app.grievance_triage_runs
    SET requires_human_review = v_review_required,
        review_reasons = v_review_reasons,
        dispatch_status = v_final_dispatch,
        target_department_agent_id = v_agent_id,
        target_agent_revision_id = v_rev_id,
        dispatched_work_item_id = v_work_id,
        human_review_status = v_human_status
    WHERE id = v_triage_id;

    -- Legal canonical transitions:
    -- 1. Validated & dispatched with no human review gate -> ASSIGNED (from SUBMITTED or TRIAGE_PENDING)
    -- 2. Needs review / failed / blocked dispatch -> TRIAGE_PENDING (from SUBMITTED)
    IF p_classification_status = 'VALIDATED'
       AND NOT v_review_required
       AND v_final_dispatch = 'DISPATCHED_TO_EMPLOYEE'
       AND v_g.status IN ('SUBMITTED', 'TRIAGE_PENDING') THEN
        UPDATE app.grievances
        SET status = 'ASSIGNED',
            version = version + 1,
            updated_at = now()
        WHERE id = p_grievance_id;

        INSERT INTO app.grievance_status_history (
            grievance_id, from_status, to_status, changed_by_user_id, actor_kind, reason_code, safe_note
        )
        VALUES (
            p_grievance_id,
            v_g.status,
            'ASSIGNED',
            v_actor_id,
            'agent',
            'VALIDATED_AND_DISPATCHED',
            'Validated routing completed and dispatched to department AI queue for officer review.'
        );
    ELSIF (v_review_required OR v_final_dispatch <> 'DISPATCHED_TO_EMPLOYEE') AND v_g.status = 'SUBMITTED' THEN
        UPDATE app.grievances
        SET status = 'TRIAGE_PENDING',
            version = version + 1,
            updated_at = now()
        WHERE id = p_grievance_id;

        INSERT INTO app.grievance_status_history (
            grievance_id, from_status, to_status, changed_by_user_id, actor_kind, reason_code, safe_note
        )
        VALUES (
            p_grievance_id,
            'SUBMITTED',
            'TRIAGE_PENDING',
            v_actor_id,
            'agent',
            CASE WHEN p_classification_status = 'FAILED' THEN 'CLASSIFICATION_FAILED'
                 WHEN v_final_dispatch <> 'DISPATCHED_TO_EMPLOYEE' THEN v_final_dispatch
                 ELSE p_validation_outcome
            END,
            'Grievance queued in triage pending human review or department employee availability.'
        );
    END IF;

    UPDATE app.workflow_runs
    SET status = CASE WHEN p_classification_status = 'FAILED' THEN 'FAILED'
                      WHEN v_review_required THEN 'WAITING_HUMAN'
                      ELSE 'SUCCEEDED'
                 END,
        completed_at = CASE WHEN p_classification_status IN ('FAILED', 'VALIDATED') THEN now() ELSE NULL END,
        updated_at = now()
    WHERE id = v_wf_run_id;

    -- Preserve worker lease fencing: do not double-increment attempt_count or clobber a LEASED
    -- row held by workflow_worker (the worker finalizes its own fenced lease after return).
    IF v_wf_job_id IS NOT NULL THEN
        UPDATE app.workflow_jobs
        SET status = CASE WHEN p_classification_status = 'FAILED' THEN 'FAILED' ELSE 'COMPLETED' END,
            attempt_count = attempt_count + 1,
            last_error_code = p_error_code,
            updated_at = now()
        WHERE id = v_wf_job_id
          AND status <> 'LEASED';
    END IF;

    INSERT INTO app.execution_events (
        workflow_run_id, grievance_id, event_type, actor_kind, actor_id, correlation_id, safe_payload
    )
    VALUES (
        v_wf_run_id,
        p_grievance_id,
        CASE WHEN p_classification_status = 'FAILED' THEN 'grievance.classification_failed'
             WHEN v_review_required THEN 'grievance.classification_needs_review'
             ELSE 'grievance.classification_validated'
        END,
        'agent',
        COALESCE(p_model_name, 'classifier'),
        v_corr_id,
        jsonb_strip_nulls(jsonb_build_object(
            'triage_run_id', v_triage_id,
            'classification_status', p_classification_status,
            'validation_outcome', p_validation_outcome,
            'dispatch_status', v_final_dispatch,
            'catalogue_version', p_catalogue_version,
            'prompt_version', p_prompt_version,
            'requires_human_review', v_review_required,
            'error_code', p_error_code
        ))
    );

    PERFORM app.append_audit_event(
        p_grievance_id,
        'agent',
        'grievance.classified_and_evaluated',
        'app.grievance_triage_runs',
        v_triage_id::text,
        'CATEGORY_MASTER_V1',
        CASE WHEN p_classification_status = 'FAILED' THEN 'FAILED' ELSE 'SUCCEEDED' END,
        jsonb_strip_nulls(jsonb_build_object(
            'classification_status', p_classification_status,
            'validation_outcome', p_validation_outcome,
            'dispatch_status', v_final_dispatch,
            'recommended_category_id', p_recommended_category_id,
            'requires_human_review', v_review_required,
            'catalogue_version', p_catalogue_version
        ))
    );

    RETURN QUERY SELECT v_triage_id, v_final_dispatch, v_work_id, false;
END;
$function$;

REVOKE ALL ON FUNCTION app.record_grievance_triage_result(
    uuid, text, text, text, text, text, text, text, text, uuid, text, uuid, text, text,
    numeric, text, text, jsonb, jsonb, text, jsonb, boolean, jsonb, boolean, text, text
) FROM PUBLIC, anon;
GRANT EXECUTE ON FUNCTION app.record_grievance_triage_result(
    uuid, text, text, text, text, text, text, text, text, uuid, text, uuid, text, text,
    numeric, text, text, jsonb, jsonb, text, jsonb, boolean, jsonb, boolean, text, text
) TO authenticated;

-- Surgical reconciliation 1: LS-2026-E6EFF340 (CLOSED)
UPDATE app.department_ai_runs
SET status = 'failed',
    error_code = 'STALE_LEASE_EXPIRED',
    error_detail = 'Reconciled orphan running state matching DEAD_LETTER inline turn lease.',
    completed_at = COALESCE(completed_at, now())
WHERE id IN (
    '3dc9c01a-1cfc-4764-a574-aad3b782d7c6',
    '10e0c8a9-cf1c-4c9f-b38b-028db0ee4f7e'
)
  AND status = 'running';

UPDATE app.workflow_runs
SET status = 'FAILED',
    completed_at = COALESCE(completed_at, now()),
    updated_at = now()
WHERE id IN (
    '9aca4f7a-b165-4ddf-bc06-5a6d0a6e0c1d',
    'd8ea96b8-8c3d-48ba-ad2f-dfd6640f93fc'
)
  AND status = 'RUNNING';

UPDATE app.workflow_jobs
SET status = 'CANCELLED',
    lease_owner = NULL,
    lease_until = NULL,
    last_error_code = 'GRIEVANCE_ALREADY_CLOSED',
    updated_at = now()
WHERE id = 'c7025f8a-ae84-49bc-8a3d-54458bd41844'
  AND status = 'PENDING';

UPDATE app.workflow_runs
SET status = 'CANCELLED',
    completed_at = COALESCE(completed_at, now()),
    updated_at = now()
WHERE id = '25294064-87a9-4b78-b4ab-a3159bc76ae8'
  AND status = 'QUEUED';

-- Surgical reconciliation 2: Advance the 4 validated, dispatched, AI-completed cases
-- from TRIAGE_PENDING -> ASSIGNED (legal canonical transition; NOT RESOLVED/CLOSED).
DO $reconcile$
DECLARE
    r RECORD;
BEGIN
    FOR r IN
        SELECT g.id, g.status, g.citizen_user_id
        FROM app.grievances g
        WHERE g.tracking_ref IN (
            'LS-2026-C5407787',
            'LS-2026-DDB32EFA',
            'LS-2026-81C801D9',
            'LS-2026-FD3A8D61'
        )
          AND g.status = 'TRIAGE_PENDING'
          AND EXISTS (
              SELECT 1 FROM app.grievance_triage_runs tr
              WHERE tr.grievance_id = g.id
                AND tr.classification_status = 'VALIDATED'
                AND tr.requires_human_review = false
                AND tr.dispatch_status = 'DISPATCHED_TO_EMPLOYEE'
          )
          AND EXISTS (
              SELECT 1 FROM app.department_ai_work_items wi
              WHERE wi.grievance_id = g.id
                AND wi.status = 'COMPLETED'
          )
    LOOP
        UPDATE app.grievances
        SET status = 'ASSIGNED',
            version = version + 1,
            updated_at = now()
        WHERE id = r.id;

        INSERT INTO app.grievance_status_history (
            grievance_id, from_status, to_status, changed_by_user_id, actor_kind, reason_code, safe_note
        )
        VALUES (
            r.id,
            r.status,
            'ASSIGNED',
            r.citizen_user_id,
            'agent',
            'VALIDATED_AND_DISPATCHED',
            'Reconciled validated routing state after completed department AI investigation; awaiting officer review.'
        );
    END LOOP;
END;
$reconcile$;
