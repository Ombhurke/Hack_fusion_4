-- Local additive migration (NOT applied to hosted Supabase).
-- Phase 1 Security, RLS, Legal Hold Binding, and Scoped Revocation Fixes
-- Covers: O04, A01, A03, A04.
--
-- Depends on:
--   20261127000400_app_users_and_staff.sql
--   20261127000500_app_grievances_and_privacy.sql
--   20261201000300_audit_consent_privacy_access_p1_p3_p4_p6_p8.sql
--   20261201000400_staff_ops_supervisor_o2_o3_o14.sql
--   20261201000600_notification_outbox_i3.sql
--   20261204001000_phase_f_notifications_and_security.sql
--   20261224000300_people_security_classification_and_lifecycle.sql

-- =============================================================================
-- 1. O04 — Scoped UPDATE RLS Policy on app.grievance_assignments
--    20261201000400 granted UPDATE (effective_to) without a matching policy.
-- =============================================================================
GRANT UPDATE (effective_to) ON TABLE app.grievance_assignments TO authenticated;

DROP POLICY IF EXISTS grievance_assignments_staff_update ON app.grievance_assignments;
CREATE POLICY grievance_assignments_staff_update ON app.grievance_assignments
    FOR UPDATE TO authenticated
    USING (
        effective_to IS NULL
        AND EXISTS (
            SELECT 1
            FROM app.grievances g
            JOIN app.staff_assignments sa
              ON sa.user_id = app.current_actor_id()
             AND sa.is_active = true
             AND (sa.expires_at IS NULL OR sa.expires_at > now())
             AND sa.department_id = g.department_id
             AND (sa.jurisdiction_id IS NULL OR sa.jurisdiction_id = g.jurisdiction_id)
             AND sa.role IN ('supervisor', 'admin')
            WHERE g.id = app.grievance_assignments.grievance_id
        )
    )
    WITH CHECK (
        EXISTS (
            SELECT 1
            FROM app.grievances g
            JOIN app.staff_assignments sa
              ON sa.user_id = app.current_actor_id()
             AND sa.is_active = true
             AND (sa.expires_at IS NULL OR sa.expires_at > now())
             AND sa.department_id = g.department_id
             AND (sa.jurisdiction_id IS NULL OR sa.jurisdiction_id = g.jurisdiction_id)
             AND sa.role IN ('supervisor', 'admin')
            WHERE g.id = app.grievance_assignments.grievance_id
        )
    );

-- =============================================================================
-- 2. A04 — Scoped UPDATE Grant + RLS Policy on app.notification_suppressions
--    Required for INSERT ... ON CONFLICT (email) DO UPDATE SET reason = ...
-- =============================================================================
GRANT UPDATE (reason) ON TABLE app.notification_suppressions TO authenticated;

DROP POLICY IF EXISTS notification_suppression_privileged_update ON app.notification_suppressions;
CREATE POLICY notification_suppression_privileged_update ON app.notification_suppressions
    FOR UPDATE TO authenticated
    USING (
        app.is_platform_admin(app.current_actor_id())
        OR EXISTS (
            SELECT 1
            FROM app.staff_assignments sa
            WHERE sa.user_id = app.current_actor_id()
              AND sa.is_active = true
              AND (sa.expires_at IS NULL OR sa.expires_at > now())
              AND sa.role IN ('supervisor', 'admin')
        )
    )
    WITH CHECK (
        app.is_platform_admin(app.current_actor_id())
        OR EXISTS (
            SELECT 1
            FROM app.staff_assignments sa
            WHERE sa.user_id = app.current_actor_id()
              AND sa.is_active = true
              AND (sa.expires_at IS NULL OR sa.expires_at > now())
              AND sa.role IN ('supervisor', 'admin')
        )
    );

-- =============================================================================
-- 3. A03 — Legal Hold Attachment-to-Grievance Binding Trigger
--    Rejects placing a hold referencing an attachment from a different grievance.
-- =============================================================================
CREATE OR REPLACE FUNCTION app.enforce_retention_hold_attachment_binding()
RETURNS trigger
LANGUAGE plpgsql
SECURITY DEFINER
SET search_path = ''
AS $$
DECLARE
    v_matches boolean := false;
BEGIN
    IF NEW.attachment_id IS NULL THEN
        RETURN NEW;
    END IF;

    SELECT EXISTS (
        SELECT 1
        FROM app.grievance_attachments ga
        WHERE ga.id = NEW.attachment_id
          AND ga.grievance_id = NEW.grievance_id
    ) INTO v_matches;

    IF NOT v_matches THEN
        SELECT EXISTS (
            SELECT 1
            FROM app.grievance_lifecycle_evidence le
            WHERE le.id = NEW.attachment_id
              AND le.grievance_id = NEW.grievance_id
        ) INTO v_matches;
    END IF;

    IF NOT v_matches THEN
        RAISE EXCEPTION 'Attachment % does not belong to grievance %.',
            NEW.attachment_id, NEW.grievance_id
            USING ERRCODE = '23514';
    END IF;

    RETURN NEW;
END;
$$;

REVOKE ALL ON FUNCTION app.enforce_retention_hold_attachment_binding() FROM PUBLIC;
DROP TRIGGER IF EXISTS trg_enforce_retention_hold_attachment_binding ON app.retention_holds;
CREATE TRIGGER trg_enforce_retention_hold_attachment_binding
    BEFORE INSERT OR UPDATE OF grievance_id, attachment_id ON app.retention_holds
    FOR EACH ROW
    EXECUTE FUNCTION app.enforce_retention_hold_attachment_binding();

-- =============================================================================
-- 4. A01 — Exact-ID Scoped Staff Assignment Revocation RPC
--    Never revokes sibling roles or unrelated jurisdictions accidentally.
-- =============================================================================
CREATE OR REPLACE FUNCTION app.admin_revoke_staff_assignment(
    p_assignment_id uuid
)
RETURNS uuid
LANGUAGE plpgsql
SECURITY DEFINER
SET search_path = ''
AS $$
DECLARE
    v_actor_id uuid;
    v_target_user_id uuid;
    v_dept_id uuid;
    v_is_active boolean;
    v_is_plat_admin boolean;
BEGIN
    v_actor_id := app.current_actor_id();
    IF v_actor_id IS NULL THEN
        RAISE EXCEPTION 'Authenticated administrator required.'
            USING ERRCODE = '42501';
    END IF;

    IF p_assignment_id IS NULL THEN
        RAISE EXCEPTION 'assignment_id is required.' USING ERRCODE = '22023';
    END IF;

    SELECT user_id, department_id, is_active
      INTO v_target_user_id, v_dept_id, v_is_active
    FROM app.staff_assignments
    WHERE id = p_assignment_id;

    IF v_target_user_id IS NULL THEN
        RAISE EXCEPTION 'Staff assignment % not found.', p_assignment_id
            USING ERRCODE = 'P0002';
    END IF;

    IF v_target_user_id = v_actor_id THEN
        RAISE EXCEPTION 'Administrators cannot revoke their own staff assignments.'
            USING ERRCODE = '42501';
    END IF;

    v_is_plat_admin := app.admin_is_active();
    IF NOT v_is_plat_admin AND NOT EXISTS (
        SELECT 1
        FROM app.staff_assignments sa
        WHERE sa.user_id = v_actor_id
          AND sa.department_id = v_dept_id
          AND sa.role = 'admin'
          AND sa.is_active = true
          AND (sa.expires_at IS NULL OR sa.expires_at > now())
    ) THEN
        RAISE EXCEPTION 'Active platform administrator or target-department admin access required.'
            USING ERRCODE = '42501';
    END IF;

    PERFORM pg_advisory_xact_lock(
        hashtext(v_target_user_id::text || ':' || v_dept_id::text)
    );

    UPDATE app.staff_assignments
    SET is_active = false,
        updated_at = now()
    WHERE id = p_assignment_id
      AND is_active = true;

    IF NOT FOUND THEN
        RAISE EXCEPTION 'Staff assignment % is already inactive.', p_assignment_id
            USING ERRCODE = 'P0002';
    END IF;

    RETURN p_assignment_id;
END;
$$;

REVOKE ALL ON FUNCTION app.admin_revoke_staff_assignment(uuid) FROM PUBLIC;
DO $$
BEGIN
    IF EXISTS (SELECT 1 FROM pg_roles WHERE rolname = 'anon') THEN
        EXECUTE 'REVOKE ALL ON FUNCTION app.admin_revoke_staff_assignment(uuid) FROM anon';
    END IF;
    IF EXISTS (SELECT 1 FROM pg_roles WHERE rolname = 'authenticated') THEN
        EXECUTE 'GRANT EXECUTE ON FUNCTION app.admin_revoke_staff_assignment(uuid) TO authenticated';
    END IF;
END
$$;
