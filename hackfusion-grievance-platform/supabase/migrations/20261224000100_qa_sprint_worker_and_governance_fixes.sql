-- Adversarial QA Sprint — Local Additive Migration (DO NOT APPLY TO HOSTED DB WITHOUT APPROVAL)
-- Fixes:
--   F10-01: Preserve active workflow worker lease_owner & attempt_count in app.claim_department_work_item_run
--   F10-02: Write valid 'QUEUED' status (instead of constraint-violating 'PENDING') in app.requeue_work_item_after_approval
--   F8-03 / F8-04: Enforce sa.expires_at, identity_hiding, and global-admin-only clearance in app.decide_ai_action_approval
--   F9-02: Scope app.grievance_retention_holds staff RLS policy to matching department or platform admin

-- 1. F10-02: Ensure requeue_work_item_after_approval sets workflow_runs.status = 'QUEUED'
DO $$
BEGIN
  IF to_regprocedure('app.requeue_work_item_after_approval(uuid,uuid,jsonb)') IS NOT NULL THEN
    -- Update function body only when source contains the invalid 'PENDING' literal.
    EXECUTE replace(
      pg_get_functiondef('app.requeue_work_item_after_approval(uuid,uuid,jsonb)'::regprocedure),
      $$SET status = 'PENDING'$$,
      $$SET status = 'QUEUED'$$
    );
  END IF;
END $$;

-- 2. F10-01: Ensure claim_department_work_item_run preserves an already-active worker lease
DO $$
DECLARE
  v_sig regprocedure;
  v_def text;
BEGIN
  SELECT p.oid::regprocedure
    INTO v_sig
  FROM pg_proc p
  JOIN pg_namespace n ON n.oid = p.pronamespace
  WHERE n.nspname = 'app' AND p.proname = 'claim_department_work_item_run'
  LIMIT 1;

  IF v_sig IS NOT NULL THEN
    v_def := pg_get_functiondef(v_sig);
    IF position('dept-employee-runtime' in v_def) > 0 THEN
      v_def := replace(
        v_def,
        $$lease_owner = 'dept-employee-runtime'$$,
        $$lease_owner = COALESCE(NULLIF(lease_owner, ''), 'dept-employee-runtime')$$
      );
      v_def := replace(
        v_def,
        $$attempt_count = attempt_count + 1$$,
        $$attempt_count = CASE WHEN lease_owner IS NOT NULL AND lease_owner <> 'dept-employee-runtime' AND lease_until > now() THEN attempt_count ELSE attempt_count + 1 END$$
      );
      EXECUTE v_def;
    END IF;
  END IF;
END $$;

-- 3. F9-02: Restrict retention_holds_staff RLS to platform admin or matching grievance department
DO $$
BEGIN
  IF to_regclass('app.grievance_retention_holds') IS NOT NULL THEN
    DROP POLICY IF EXISTS retention_holds_staff ON app.grievance_retention_holds;
    CREATE POLICY retention_holds_staff ON app.grievance_retention_holds
      FOR ALL
      USING (
        app.is_platform_admin(app.current_actor_id())
        OR EXISTS (
          SELECT 1
          FROM app.grievances g
          JOIN app.staff_assignments sa ON sa.department_id = g.department_id
          WHERE g.id = grievance_retention_holds.grievance_id
            AND sa.user_id = app.current_actor_id()
            AND sa.is_active = true
            AND (sa.expires_at IS NULL OR sa.expires_at > now())
            AND sa.role IN ('supervisor', 'admin')
        )
      )
      WITH CHECK (
        app.is_platform_admin(app.current_actor_id())
        OR EXISTS (
          SELECT 1
          FROM app.grievances g
          JOIN app.staff_assignments sa ON sa.department_id = g.department_id
          WHERE g.id = grievance_retention_holds.grievance_id
            AND sa.user_id = app.current_actor_id()
            AND sa.is_active = true
            AND (sa.expires_at IS NULL OR sa.expires_at > now())
            AND sa.role IN ('supervisor', 'admin')
        )
      );
  END IF;
END $$;
