-- =============================================================================
-- LokSuno Isolated Local PostgreSQL Rehearsal & RLS Verification Script
-- Covers local additive migrations:
--   20261224000100_qa_sprint_worker_and_governance_fixes.sql
--   20261224000200_admin_get_user_by_id.sql
--   20261224000300_people_security_classification_and_lifecycle.sql
--   20261224000400_phase1_rls_legal_hold_and_lifecycle_fixes.sql
--
-- SAFETY: MUST ONLY run against a disposable local PostgreSQL database.
-- Requires session GUC: SET loksuno.rehearsal_env = 'isolated_local';
-- Runs all verification assertions inside a transaction and ends with ROLLBACK.
-- =============================================================================

DO $$
BEGIN
    IF COALESCE(current_setting('loksuno.rehearsal_env', true), '') <> 'isolated_local' THEN
        RAISE EXCEPTION
            'ABORTED: Set loksuno.rehearsal_env = ''isolated_local'' on a disposable local DB only.';
    END IF;
    IF current_database() IN ('postgres', 'production', 'staging') THEN
        RAISE NOTICE 'Warning: running on database "%"; verify this is strictly local.', current_database();
    END IF;
END
$$;

BEGIN;

-- 1. Verify required functions exist from 20261224000200..000400
DO $$
DECLARE
    v_fn text;
    v_required text[] := ARRAY[
        'app.admin_get_user_summary_v2(uuid)',
        'app.admin_get_person_detail(uuid)',
        'app.admin_find_user_by_email(text)',
        'app.admin_list_people(text,text,uuid,uuid,text,integer,integer)',
        'app.admin_get_unstaffed_scopes(integer)',
        'app.admin_revoke_staff_assignment(uuid)',
        'app.enforce_retention_hold_attachment_binding()'
    ];
BEGIN
    FOREACH v_fn IN ARRAY v_required LOOP
        IF to_regprocedure(v_fn) IS NULL THEN
            RAISE EXCEPTION 'Missing required function: %', v_fn;
        END IF;
    END LOOP;
    RAISE NOTICE 'PASS: All 20261224000200..000400 RPC/trigger functions present.';
END
$$;

-- 2. Verify O04 UPDATE RLS policy exists on app.grievance_assignments
DO $$
BEGIN
    IF NOT EXISTS (
        SELECT 1
        FROM pg_policies
        WHERE schemaname = 'app'
          AND tablename = 'grievance_assignments'
          AND cmd = 'UPDATE'
          AND policyname = 'grievance_assignments_staff_update'
    ) THEN
        RAISE EXCEPTION 'FAIL (O04): Missing UPDATE policy grievance_assignments_staff_update';
    END IF;
    RAISE NOTICE 'PASS (O04): UPDATE policy present on app.grievance_assignments.';
END
$$;

-- 3. Verify A04 UPDATE grant & RLS policy on app.notification_suppressions
DO $$
BEGIN
    IF NOT EXISTS (
        SELECT 1
        FROM pg_policies
        WHERE schemaname = 'app'
          AND tablename = 'notification_suppressions'
          AND cmd = 'UPDATE'
          AND policyname = 'notification_suppression_privileged_update'
    ) THEN
        RAISE EXCEPTION 'FAIL (A04): Missing UPDATE policy notification_suppression_privileged_update';
    END IF;
    IF NOT has_column_privilege('authenticated', 'app.notification_suppressions', 'reason', 'UPDATE') THEN
        RAISE EXCEPTION 'FAIL (A04): Role authenticated lacks UPDATE(reason) on app.notification_suppressions';
    END IF;
    RAISE NOTICE 'PASS (A04): UPDATE(reason) grant & RLS policy present on app.notification_suppressions.';
END
$$;

-- 4. Verify A03 attachment-to-grievance binding trigger on app.retention_holds
DO $$
BEGIN
    IF NOT EXISTS (
        SELECT 1
        FROM pg_trigger t
        JOIN pg_class c ON c.oid = t.tgrelid
        JOIN pg_namespace n ON n.oid = c.relnamespace
        WHERE n.nspname = 'app'
          AND c.relname = 'retention_holds'
          AND t.tgname = 'trg_enforce_retention_hold_attachment_binding'
          AND NOT t.tgisinternal
    ) THEN
        RAISE EXCEPTION 'FAIL (A03): Missing trigger trg_enforce_retention_hold_attachment_binding';
    END IF;
    RAISE NOTICE 'PASS (A03): Retention hold attachment binding trigger present.';
END
$$;

-- 5. Verify last-platform-admin trigger on app.platform_admins
DO $$
BEGIN
    IF NOT EXISTS (
        SELECT 1
        FROM pg_trigger t
        JOIN pg_class c ON c.oid = t.tgrelid
        JOIN pg_namespace n ON n.oid = c.relnamespace
        WHERE n.nspname = 'app'
          AND c.relname = 'platform_admins'
          AND t.tgname = 'trg_prevent_last_platform_admin_removal'
          AND NOT t.tgisinternal
    ) THEN
        RAISE EXCEPTION 'FAIL (A01): Missing trigger trg_prevent_last_platform_admin_removal';
    END IF;
    RAISE NOTICE 'PASS (A01): Last platform admin protection trigger present.';
END
$$;

ROLLBACK;
