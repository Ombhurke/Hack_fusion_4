-- UNAPPLIED LOCAL MIGRATION — DO NOT APPLY TO HOSTED SUPABASE WITHOUT EXPLICIT APPROVAL.
-- Rehearse in an isolated PostgreSQL/Supabase clone before production rollout.
--
-- Version: 20261229000200 (Phase 1A — non-colliding; live schema_migrations ends at
--   20261229000100 | fix_contractor_communication_logs_update_grant).
--
-- Purpose (Phase 1A — Critical Targeted Security & Outbox Fixes ONLY):
--   1. Enable + FORCE RLS on department_mailbox_secrets & department_mailbox_oauth_states
--      (existing backend_worker_scoped_access policies were inert while relrowsecurity=false).
--   2. Grant scoped worker access & RLS policies on app.outbox_events and app.consent_records
--      (plus public_rate_limits / public_security_events).
--   3. Add backend-worker-only SECURITY DEFINER RPC app.resolve_notification_contact(uuid).
--   4. Add minimal call-audit columns to live app.contractor_assignments (zero duplicates).
--   5. Guard single active grievance assignment uniqueness on app.grievance_assignments.
--   6. Restore approved Option A role taxonomy ('officer', 'supervisor', 'admin') on
--      app.staff_assignments_role_check (creates ZERO artificial supervisor accounts).
--
-- Note:
--   - Bulk FORCE ROW LEVEL SECURITY on the remaining 28 live tables is intentionally split
--     into 20261229000300_force_rls_live_tables_hardening.sql (Phase 1B) for separate
--     isolated regression rehearsal.

-- =============================================================================
-- 1. Enable & FORCE RLS on mailbox secret tables (existing policies were inert!)
-- =============================================================================
DO $$
DECLARE
    tbl text;
BEGIN
    FOREACH tbl IN ARRAY ARRAY[
        'app.department_mailbox_secrets',
        'app.department_mailbox_oauth_states'
    ] LOOP
        IF to_regclass(tbl) IS NOT NULL THEN
            EXECUTE format('REVOKE ALL ON TABLE %s FROM PUBLIC, anon, authenticated', tbl);
            EXECUTE format('ALTER TABLE %s ENABLE ROW LEVEL SECURITY', tbl);
            EXECUTE format('ALTER TABLE %s FORCE ROW LEVEL SECURITY', tbl);
        END IF;
    END LOOP;
END
$$;

-- =============================================================================
-- 2. Scoped grants & policies on app.outbox_events, app.consent_records & rate limits
--    (Previously loksuno_service_worker got InsufficientPrivilege on outbox & consent!)
-- =============================================================================
DO $$
BEGIN
    IF to_regclass('app.outbox_events') IS NOT NULL THEN
        ALTER TABLE app.outbox_events ENABLE ROW LEVEL SECURITY;
        ALTER TABLE app.outbox_events FORCE ROW LEVEL SECURITY;
        REVOKE ALL ON TABLE app.outbox_events FROM PUBLIC, anon, authenticated;

        IF EXISTS (SELECT 1 FROM pg_roles WHERE rolname = 'loksuno_service_worker') THEN
            GRANT SELECT, INSERT, UPDATE ON TABLE app.outbox_events TO loksuno_service_worker;
            DROP POLICY IF EXISTS outbox_events_worker_access ON app.outbox_events;
            CREATE POLICY outbox_events_worker_access ON app.outbox_events
                FOR ALL TO loksuno_service_worker
                USING (current_setting('app.execution_context', true) = 'backend_worker')
                WITH CHECK (current_setting('app.execution_context', true) = 'backend_worker');
        END IF;
    END IF;

    IF to_regclass('app.consent_records') IS NOT NULL
       AND EXISTS (SELECT 1 FROM pg_roles WHERE rolname = 'loksuno_service_worker') THEN
        GRANT SELECT ON TABLE app.consent_records TO loksuno_service_worker;
        DROP POLICY IF EXISTS consent_records_worker_select ON app.consent_records;
        CREATE POLICY consent_records_worker_select ON app.consent_records
            FOR SELECT TO loksuno_service_worker
            USING (current_setting('app.execution_context', true) = 'backend_worker');
    END IF;

    IF to_regclass('app.public_rate_limits') IS NOT NULL THEN
        -- Intentionally dormant/superseded by app.public_rate_limit_windows (zero code/fn refs).
        -- Enforce explicit deny-all rather than granting unnecessary worker privileges.
        REVOKE ALL ON TABLE app.public_rate_limits FROM PUBLIC, anon, authenticated;
        IF EXISTS (SELECT 1 FROM pg_roles WHERE rolname = 'loksuno_service_worker') THEN
            REVOKE ALL ON TABLE app.public_rate_limits FROM loksuno_service_worker;
        END IF;
        DROP POLICY IF EXISTS public_rate_limits_worker_access ON app.public_rate_limits;
        ALTER TABLE app.public_rate_limits ENABLE ROW LEVEL SECURITY;
        ALTER TABLE app.public_rate_limits FORCE ROW LEVEL SECURITY;
    END IF;

    IF to_regclass('app.public_security_events') IS NOT NULL THEN
        -- Intentionally dormant (zero code/fn refs). Enforce explicit deny-all.
        REVOKE ALL ON TABLE app.public_security_events FROM PUBLIC, anon, authenticated;
        IF EXISTS (SELECT 1 FROM pg_roles WHERE rolname = 'loksuno_service_worker') THEN
            REVOKE ALL ON TABLE app.public_security_events FROM loksuno_service_worker;
        END IF;
        DROP POLICY IF EXISTS public_security_events_worker_access ON app.public_security_events;
        ALTER TABLE app.public_security_events ENABLE ROW LEVEL SECURITY;
        ALTER TABLE app.public_security_events FORCE ROW LEVEL SECURITY;
    END IF;
END
$$;

-- =============================================================================
-- 3. Minimal backend-worker-only contact resolver RPC
--    Never exposes auth.users rows to anon/authenticated or external callers.
-- =============================================================================
CREATE OR REPLACE FUNCTION app.resolve_notification_contact(p_user_id uuid)
RETURNS TABLE (
    user_id uuid,
    display_name text,
    email text,
    email_verified boolean,
    phone_e164 text,
    phone_verified boolean,
    whatsapp_e164 text,
    whatsapp_verified boolean,
    whatsapp_opt_in boolean,
    whatsapp_opted_out_at timestamptz,
    preferred_language text,
    milestone_events_enabled boolean,
    verification_requests_enabled boolean,
    email_suppressed boolean
)
LANGUAGE plpgsql
STABLE
SECURITY DEFINER
SET search_path = ''
AS $$
BEGIN
    IF current_setting('app.execution_context', true) IS DISTINCT FROM 'backend_worker' THEN
        RAISE EXCEPTION 'Backend worker execution context required.'
            USING ERRCODE = '42501';
    END IF;

    RETURN QUERY
    SELECT
        u.id AS user_id,
        COALESCE(NULLIF(btrim(up.display_name), ''), 'User') AS display_name,
        NULLIF(lower(btrim(COALESCE(u.email::text, ''))), '') AS email,
        (u.email_confirmed_at IS NOT NULL OR COALESCE(up.email_verified, false)) AS email_verified,
        COALESCE(
            NULLIF(btrim(up.verified_phone_e164), ''),
            NULLIF(btrim(COALESCE(u.phone::text, '')), '')
        ) AS phone_e164,
        (u.phone_confirmed_at IS NOT NULL OR COALESCE(up.phone_verified, false)) AS phone_verified,
        cnp.whatsapp_e164,
        COALESCE(cnp.whatsapp_verified, false) AS whatsapp_verified,
        COALESCE(cnp.whatsapp_opt_in, false) AS whatsapp_opt_in,
        cnp.whatsapp_opted_out_at,
        COALESCE(cnp.preferred_language, up.preferred_language, 'en') AS preferred_language,
        COALESCE(cnp.milestone_events_enabled, true) AS milestone_events_enabled,
        COALESCE(cnp.verification_requests_enabled, true) AS verification_requests_enabled,
        EXISTS (
            SELECT 1 FROM app.notification_suppressions ns
            WHERE u.email IS NOT NULL AND lower(ns.email) = lower(u.email::text)
        ) AS email_suppressed
    FROM auth.users u
    LEFT JOIN app.user_profiles up ON up.id = u.id
    LEFT JOIN app.citizen_notification_preferences cnp ON cnp.user_id = u.id
    WHERE u.id = p_user_id
      AND u.deleted_at IS NULL
      AND (u.banned_until IS NULL OR u.banned_until <= now())
    LIMIT 1;
END;
$$;

REVOKE ALL ON FUNCTION app.resolve_notification_contact(uuid) FROM PUBLIC;
DO $$
BEGIN
    IF EXISTS (SELECT 1 FROM pg_roles WHERE rolname = 'anon') THEN
        EXECUTE 'REVOKE ALL ON FUNCTION app.resolve_notification_contact(uuid) FROM anon';
    END IF;
    IF EXISTS (SELECT 1 FROM pg_roles WHERE rolname = 'authenticated') THEN
        EXECUTE 'REVOKE ALL ON FUNCTION app.resolve_notification_contact(uuid) FROM authenticated';
    END IF;
    IF EXISTS (SELECT 1 FROM pg_roles WHERE rolname = 'loksuno_service_worker') THEN
        EXECUTE 'GRANT EXECUTE ON FUNCTION app.resolve_notification_contact(uuid) TO loksuno_service_worker';
    END IF;
END
$$;

-- =============================================================================
-- 4. Minimal additive audit fields on live app.contractor_assignments
--    (Zero duplicate tables created.)
-- =============================================================================
DO $$
BEGIN
    IF to_regclass('app.contractor_assignments') IS NOT NULL THEN
        ALTER TABLE app.contractor_assignments
            ADD COLUMN IF NOT EXISTS elevenlabs_conversation_id text NULL,
            ADD COLUMN IF NOT EXISTS twilio_call_sid text NULL,
            ADD COLUMN IF NOT EXISTS escalation_reason text NULL,
            ADD COLUMN IF NOT EXISTS escalated_at timestamptz NULL,
            ADD COLUMN IF NOT EXISTS clarification_note text NULL,
            ADD COLUMN IF NOT EXISTS ack_decision_source text NULL;
    END IF;
END
$$;

-- =============================================================================
-- 5. Single active assignment guard (run pre-check before hosted apply:
--      SELECT grievance_id, COUNT(*) FROM app.grievance_assignments
--      WHERE effective_to IS NULL GROUP BY grievance_id HAVING COUNT(*) > 1;)
-- =============================================================================
DO $$
BEGIN
    IF to_regclass('app.grievance_assignments') IS NOT NULL THEN
        EXECUTE 'CREATE UNIQUE INDEX IF NOT EXISTS uq_grievance_single_active_assignment '
             || 'ON app.grievance_assignments (grievance_id) WHERE effective_to IS NULL';
    END IF;
END
$$;

-- =============================================================================
-- 6. Approved Option A: Restore 'supervisor' to app.staff_assignments_role_check
--    Matches existing repo RLS policies, triggers, and backend RBAC services.
--    Creates ZERO artificial supervisor accounts.
-- =============================================================================
DO $$
BEGIN
    IF to_regclass('app.staff_assignments') IS NOT NULL THEN
        ALTER TABLE app.staff_assignments
            DROP CONSTRAINT IF EXISTS staff_assignments_role_check;
        ALTER TABLE app.staff_assignments
            ADD CONSTRAINT staff_assignments_role_check
            CHECK (role IN ('officer', 'supervisor', 'admin'));
    END IF;
END
$$;
