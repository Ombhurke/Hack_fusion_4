-- Local additive migration (NOT applied to hosted Supabase).
-- People Page Security, Effective-Role Classification, Lifecycle & Last-Admin Guard.
--
-- Depends on:
--   20261127000400_app_users_and_staff.sql (app.staff_assignments, app.user_profiles)
--   20261201000300_audit_consent_privacy_access_p1_p3_p4_p6_p8.sql (app.staff_provisioning_audit)
--   20261202000100_platform_admins.sql (app.platform_admins, app.admin_is_active)
--   20261221000100_d3_operations_authority_sla_and_idempotency.sql (expires_at column)
--   20261224000200_admin_get_user_by_id.sql

-- Ensure optional expiry column exists for standalone rehearsal compatibility.
ALTER TABLE app.staff_assignments
    ADD COLUMN IF NOT EXISTS expires_at timestamptz NULL;

-- =============================================================================
-- 1. Self-modification & Last-Active-Platform-Admin Trigger Guard
-- =============================================================================
CREATE OR REPLACE FUNCTION app.prevent_last_platform_admin_removal()
RETURNS trigger
LANGUAGE plpgsql
SECURITY DEFINER
SET search_path = ''
AS $$
DECLARE
    v_actor_id uuid;
    v_other_active boolean;
BEGIN
    PERFORM pg_advisory_xact_lock(hashtext('app.platform_admins.last_guard'));
    v_actor_id := app.current_actor_id();

    IF OLD.is_active = true AND (TG_OP = 'DELETE' OR NEW.is_active = false) THEN
        IF v_actor_id IS NOT NULL AND OLD.user_id = v_actor_id THEN
            RAISE EXCEPTION 'Platform administrators cannot deactivate or remove their own access.'
                USING ERRCODE = '42501';
        END IF;

        SELECT EXISTS (
            SELECT 1
            FROM app.platform_admins pa
            WHERE pa.is_active = true
              AND pa.user_id <> OLD.user_id
        ) INTO v_other_active;

        IF NOT v_other_active THEN
            RAISE EXCEPTION 'Cannot remove or deactivate the last active platform administrator.'
                USING ERRCODE = '42501';
        END IF;
    END IF;

    IF TG_OP = 'DELETE' THEN
        RETURN OLD;
    END IF;
    RETURN NEW;
END;
$$;

REVOKE ALL ON FUNCTION app.prevent_last_platform_admin_removal() FROM PUBLIC;
DROP TRIGGER IF EXISTS trg_prevent_last_platform_admin_removal ON app.platform_admins;
CREATE TRIGGER trg_prevent_last_platform_admin_removal
    BEFORE UPDATE OR DELETE ON app.platform_admins
    FOR EACH ROW
    EXECUTE FUNCTION app.prevent_last_platform_admin_removal();

-- =============================================================================
-- 2. Effective Summary Counts (all staff roles + expiry + unstaffed scopes)
-- =============================================================================
DROP FUNCTION IF EXISTS app.admin_get_user_summary_v2();
CREATE OR REPLACE FUNCTION app.admin_get_user_summary_v2()
RETURNS TABLE (
    total_users bigint,
    total_staff bigint,
    active_staff bigint,
    total_officers bigint,
    active_officers bigint,
    platform_admins bigint,
    pending_invites bigint,
    unstaffed_scopes bigint
)
LANGUAGE plpgsql
STABLE
SECURITY DEFINER
SET search_path = ''
AS $$
BEGIN
    IF NOT app.admin_is_active() THEN
        RAISE EXCEPTION 'Active platform administrator access required.'
            USING ERRCODE = '42501';
    END IF;

    RETURN QUERY
    SELECT
        (SELECT COUNT(*) FROM auth.users)::bigint AS total_users,
        (SELECT COUNT(DISTINCT sa.user_id)
         FROM app.staff_assignments sa
         WHERE sa.role IN ('officer', 'supervisor', 'admin'))::bigint AS total_staff,
        (SELECT COUNT(DISTINCT sa.user_id)
         FROM app.staff_assignments sa
         WHERE sa.role IN ('officer', 'supervisor', 'admin')
           AND sa.is_active = true
           AND (sa.expires_at IS NULL OR sa.expires_at > now()))::bigint AS active_staff,
        (SELECT COUNT(DISTINCT sa.user_id)
         FROM app.staff_assignments sa
         WHERE sa.role = 'officer')::bigint AS total_officers,
        (SELECT COUNT(DISTINCT sa.user_id)
         FROM app.staff_assignments sa
         WHERE sa.role = 'officer'
           AND sa.is_active = true
           AND (sa.expires_at IS NULL OR sa.expires_at > now()))::bigint AS active_officers,
        (SELECT COUNT(*)
         FROM app.platform_admins pa
         WHERE pa.is_active = true)::bigint AS platform_admins,
        (SELECT COUNT(*)
         FROM auth.users u
         WHERE u.email_confirmed_at IS NULL AND u.invited_at IS NOT NULL)::bigint AS pending_invites,
        (SELECT COUNT(*)
         FROM app.department_jurisdictions dj
         WHERE NOT EXISTS (
             SELECT 1
             FROM app.staff_assignments sa
             WHERE sa.department_id = dj.department_id
               AND sa.is_active = true
               AND (sa.expires_at IS NULL OR sa.expires_at > now())
               AND (sa.jurisdiction_id IS NULL OR sa.jurisdiction_id = dj.jurisdiction_id)
         ))::bigint AS unstaffed_scopes;
END;
$$;

REVOKE ALL ON FUNCTION app.admin_get_user_summary_v2() FROM PUBLIC;
DO $$
BEGIN
    IF EXISTS (SELECT 1 FROM pg_roles WHERE rolname = 'anon') THEN
        EXECUTE 'REVOKE ALL ON FUNCTION app.admin_get_user_summary_v2() FROM anon';
    END IF;
    IF EXISTS (SELECT 1 FROM pg_roles WHERE rolname = 'authenticated') THEN
        EXECUTE 'GRANT EXECUTE ON FUNCTION app.admin_get_user_summary_v2() TO authenticated';
    END IF;
END
$$;

-- =============================================================================
-- 3. Authoritative Deduped People Directory RPC (multi-role, expiry, intersect)
-- =============================================================================
CREATE OR REPLACE FUNCTION app.admin_list_people(
    p_user_type text DEFAULT 'staff',
    p_staff_status text DEFAULT 'all',
    p_department_id uuid DEFAULT NULL,
    p_jurisdiction_id uuid DEFAULT NULL,
    p_search text DEFAULT NULL,
    p_limit int DEFAULT 20,
    p_offset int DEFAULT 0
)
RETURNS TABLE (
    user_id uuid,
    display_name text,
    email text,
    user_type text,
    is_platform_admin boolean,
    staff_roles text[],
    department_id uuid,
    department_name text,
    jurisdiction_id uuid,
    jurisdiction_name text,
    assigned_departments text[],
    assignment_count int,
    status text,
    assignment_id uuid,
    assignments_json jsonb,
    created_at timestamptz,
    total_count bigint
)
LANGUAGE plpgsql
STABLE
SECURITY DEFINER
SET search_path = ''
AS $$
DECLARE
    v_search text := NULLIF(btrim(p_search), '');
    v_limit int := GREATEST(1, LEAST(COALESCE(p_limit, 20), 100));
    v_offset int := GREATEST(0, COALESCE(p_offset, 0));
    v_now timestamptz := now();
BEGIN
    IF NOT app.admin_is_active() THEN
        RAISE EXCEPTION 'Active platform administrator access required.'
            USING ERRCODE = '42501';
    END IF;

    RETURN QUERY
    WITH annotated_assignments AS (
        SELECT
            sa.id,
            sa.user_id,
            sa.role,
            sa.department_id,
            d.department_name,
            sa.jurisdiction_id,
            j.name AS jurisdiction_name,
            sa.is_active,
            sa.expires_at,
            sa.created_at,
            sa.updated_at,
            CASE
                WHEN sa.is_active = true AND (sa.expires_at IS NULL OR sa.expires_at > v_now)
                    THEN 'active'
                WHEN sa.is_active = true AND sa.expires_at IS NOT NULL AND sa.expires_at <= v_now
                    THEN 'expired'
                ELSE 'revoked'
            END AS effective_status
        FROM app.staff_assignments sa
        JOIN app.departments d ON d.id = sa.department_id
        LEFT JOIN app.jurisdictions j ON j.id = sa.jurisdiction_id
        WHERE sa.role IN ('officer', 'supervisor', 'admin')
    ),
    per_user_agg AS (
        SELECT
            aa.user_id,
            ARRAY_AGG(DISTINCT aa.role ORDER BY aa.role)
                FILTER (WHERE aa.effective_status = 'active') AS active_roles,
            ARRAY_AGG(DISTINCT aa.department_name ORDER BY aa.department_name)
                FILTER (WHERE aa.effective_status = 'active') AS active_departments,
            COUNT(*) FILTER (WHERE aa.effective_status = 'active')::int AS active_count,
            COUNT(*) FILTER (WHERE aa.effective_status = 'expired')::int AS expired_count,
            COUNT(*)::int AS total_assign_count,
            COALESCE(
                JSONB_AGG(
                    JSONB_BUILD_OBJECT(
                        'id', aa.id,
                        'role', aa.role,
                        'department_id', aa.department_id,
                        'department_name', aa.department_name,
                        'jurisdiction_id', aa.jurisdiction_id,
                        'jurisdiction_name', aa.jurisdiction_name,
                        'is_active', aa.is_active,
                        'expires_at', aa.expires_at,
                        'effective_status', aa.effective_status,
                        'created_at', aa.created_at,
                        'updated_at', aa.updated_at
                    )
                    ORDER BY
                        CASE aa.effective_status WHEN 'active' THEN 0 WHEN 'expired' THEN 1 ELSE 2 END,
                        CASE aa.role WHEN 'admin' THEN 0 WHEN 'supervisor' THEN 1 ELSE 2 END,
                        aa.department_name ASC
                ),
                '[]'::jsonb
            ) AS assignments_json
        FROM annotated_assignments aa
        GROUP BY aa.user_id
    ),
    primary_assign AS (
        SELECT DISTINCT ON (aa.user_id)
            aa.user_id,
            aa.id AS assignment_id,
            aa.department_id,
            aa.department_name,
            aa.jurisdiction_id,
            aa.jurisdiction_name
        FROM annotated_assignments aa
        ORDER BY
            aa.user_id,
            CASE aa.effective_status WHEN 'active' THEN 0 WHEN 'expired' THEN 1 ELSE 2 END,
            CASE aa.role WHEN 'admin' THEN 0 WHEN 'supervisor' THEN 1 ELSE 2 END,
            aa.updated_at DESC,
            aa.created_at DESC
    ),
    joined AS (
        SELECT
            u.id AS user_id,
            COALESCE(
                NULLIF(btrim(up.display_name), ''),
                split_part(COALESCE(u.email::text, ''), '@', 1),
                u.id::text
            ) AS display_name,
            COALESCE(u.email::text, '') AS email,
            (pa.user_id IS NOT NULL) AS is_platform_admin,
            COALESCE(agg.active_roles, ARRAY[]::text[]) AS staff_roles,
            CASE
                WHEN pa.user_id IS NOT NULL THEN 'Admin'
                WHEN COALESCE(agg.total_assign_count, 0) > 0 THEN 'Officer'
                ELSE 'Citizen'
            END AS user_type,
            pr.department_id,
            pr.department_name,
            pr.jurisdiction_id,
            pr.jurisdiction_name,
            COALESCE(agg.active_departments, ARRAY[]::text[]) AS assigned_departments,
            COALESCE(agg.active_count, 0) AS assignment_count,
            CASE
                WHEN u.email_confirmed_at IS NULL AND u.invited_at IS NOT NULL THEN 'Pending'
                WHEN COALESCE(agg.active_count, 0) > 0 THEN 'Active'
                WHEN pa.user_id IS NOT NULL THEN 'Active'
                WHEN COALESCE(agg.expired_count, 0) > 0 THEN 'Expired'
                WHEN COALESCE(agg.total_assign_count, 0) > 0 THEN 'Inactive'
                ELSE 'Active'
            END AS status,
            pr.assignment_id,
            COALESCE(agg.assignments_json, '[]'::jsonb) AS assignments_json,
            u.created_at,
            COALESCE(agg.total_assign_count, 0) AS total_assign_count
        FROM auth.users u
        LEFT JOIN app.user_profiles up ON up.id = u.id
        LEFT JOIN app.platform_admins pa ON pa.user_id = u.id AND pa.is_active = true
        LEFT JOIN per_user_agg agg ON agg.user_id = u.id
        LEFT JOIN primary_assign pr ON pr.user_id = u.id
    ),
    filtered AS (
        SELECT j.*
        FROM joined j
        WHERE (
            p_user_type = 'all'
            OR (p_user_type = 'staff' AND (j.total_assign_count > 0 OR j.is_platform_admin))
            OR (p_user_type = 'citizen' AND NOT j.is_platform_admin AND j.total_assign_count = 0)
            OR (p_user_type = 'officer' AND (
                'officer' = ANY(j.staff_roles)
                OR EXISTS (
                    SELECT 1 FROM annotated_assignments ax
                    WHERE ax.user_id = j.user_id AND ax.role = 'officer'
                )
            ))
            OR (p_user_type = 'supervisor' AND (
                'supervisor' = ANY(j.staff_roles)
                OR EXISTS (
                    SELECT 1 FROM annotated_assignments ax
                    WHERE ax.user_id = j.user_id AND ax.role = 'supervisor'
                )
            ))
            OR (p_user_type = 'dept_admin' AND (
                'admin' = ANY(j.staff_roles)
                OR EXISTS (
                    SELECT 1 FROM annotated_assignments ax
                    WHERE ax.user_id = j.user_id AND ax.role = 'admin'
                )
            ))
            OR (p_user_type = 'admin' AND j.is_platform_admin)
        )
        AND (
            p_staff_status = 'all'
            OR (p_staff_status = 'active' AND j.status = 'Active')
            OR (p_staff_status = 'expired' AND j.status = 'Expired')
            OR (p_staff_status = 'inactive' AND j.status = 'Inactive')
            OR (p_staff_status = 'pending' AND j.status = 'Pending')
        )
        AND (
            (p_department_id IS NULL AND p_jurisdiction_id IS NULL)
            OR EXISTS (
                SELECT 1
                FROM annotated_assignments ax
                WHERE ax.user_id = j.user_id
                  AND (p_department_id IS NULL OR ax.department_id = p_department_id)
                  AND (
                      p_jurisdiction_id IS NULL
                      OR ax.jurisdiction_id = p_jurisdiction_id
                      OR ax.jurisdiction_id IS NULL
                  )
            )
        )
        AND (
            v_search IS NULL
            OR j.display_name ILIKE '%' || v_search || '%'
            OR j.email ILIKE '%' || v_search || '%'
        )
    )
    SELECT
        f.user_id,
        f.display_name,
        f.email,
        f.user_type,
        f.is_platform_admin,
        f.staff_roles,
        f.department_id,
        f.department_name,
        f.jurisdiction_id,
        f.jurisdiction_name,
        f.assigned_departments,
        f.assignment_count,
        f.status,
        f.assignment_id,
        f.assignments_json,
        f.created_at,
        COUNT(*) OVER() AS total_count
    FROM filtered f
    ORDER BY f.created_at DESC, f.email ASC
    LIMIT v_limit
    OFFSET v_offset;
END;
$$;

REVOKE ALL ON FUNCTION app.admin_list_people(text, text, uuid, uuid, text, int, int) FROM PUBLIC;
DO $$
BEGIN
    IF EXISTS (SELECT 1 FROM pg_roles WHERE rolname = 'anon') THEN
        EXECUTE 'REVOKE ALL ON FUNCTION app.admin_list_people(text, text, uuid, uuid, text, int, int) FROM anon';
    END IF;
    IF EXISTS (SELECT 1 FROM pg_roles WHERE rolname = 'authenticated') THEN
        EXECUTE 'GRANT EXECUTE ON FUNCTION app.admin_list_people(text, text, uuid, uuid, text, int, int) TO authenticated';
    END IF;
END
$$;

-- =============================================================================
-- 4. Direct Single-User Lookup (all assignments + audit history, no 100-row scan)
-- =============================================================================
CREATE OR REPLACE FUNCTION app.admin_get_person_detail(p_user_id uuid)
RETURNS TABLE (
    user_id uuid,
    display_name text,
    email text,
    user_type text,
    is_platform_admin boolean,
    staff_roles text[],
    department_id uuid,
    department_name text,
    jurisdiction_id uuid,
    jurisdiction_name text,
    assigned_departments text[],
    assignment_count int,
    status text,
    assignment_id uuid,
    assignments_json jsonb,
    audit_history_json jsonb,
    created_at timestamptz
)
LANGUAGE plpgsql
STABLE
SECURITY DEFINER
SET search_path = ''
AS $$
DECLARE
    v_now timestamptz := now();
BEGIN
    IF NOT app.admin_is_active() THEN
        RAISE EXCEPTION 'Active platform administrator access required.'
            USING ERRCODE = '42501';
    END IF;

    RETURN QUERY
    WITH annotated_assignments AS (
        SELECT
            sa.id,
            sa.user_id,
            sa.role,
            sa.department_id,
            d.department_name,
            sa.jurisdiction_id,
            j.name AS jurisdiction_name,
            sa.is_active,
            sa.expires_at,
            sa.created_at,
            sa.updated_at,
            CASE
                WHEN sa.is_active = true AND (sa.expires_at IS NULL OR sa.expires_at > v_now)
                    THEN 'active'
                WHEN sa.is_active = true AND sa.expires_at IS NOT NULL AND sa.expires_at <= v_now
                    THEN 'expired'
                ELSE 'revoked'
            END AS effective_status
        FROM app.staff_assignments sa
        JOIN app.departments d ON d.id = sa.department_id
        LEFT JOIN app.jurisdictions j ON j.id = sa.jurisdiction_id
        WHERE sa.user_id = p_user_id
          AND sa.role IN ('officer', 'supervisor', 'admin')
    ),
    agg AS (
        SELECT
            ARRAY_AGG(DISTINCT aa.role ORDER BY aa.role)
                FILTER (WHERE aa.effective_status = 'active') AS active_roles,
            ARRAY_AGG(DISTINCT aa.department_name ORDER BY aa.department_name)
                FILTER (WHERE aa.effective_status = 'active') AS active_departments,
            COUNT(*) FILTER (WHERE aa.effective_status = 'active')::int AS active_count,
            COUNT(*) FILTER (WHERE aa.effective_status = 'expired')::int AS expired_count,
            COUNT(*)::int AS total_assign_count,
            COALESCE(
                JSONB_AGG(
                    JSONB_BUILD_OBJECT(
                        'id', aa.id,
                        'role', aa.role,
                        'department_id', aa.department_id,
                        'department_name', aa.department_name,
                        'jurisdiction_id', aa.jurisdiction_id,
                        'jurisdiction_name', aa.jurisdiction_name,
                        'is_active', aa.is_active,
                        'expires_at', aa.expires_at,
                        'effective_status', aa.effective_status,
                        'created_at', aa.created_at,
                        'updated_at', aa.updated_at
                    )
                    ORDER BY
                        CASE aa.effective_status WHEN 'active' THEN 0 WHEN 'expired' THEN 1 ELSE 2 END,
                        CASE aa.role WHEN 'admin' THEN 0 WHEN 'supervisor' THEN 1 ELSE 2 END,
                        aa.department_name ASC
                ),
                '[]'::jsonb
            ) AS assignments_json
        FROM annotated_assignments aa
    ),
    primary_assign AS (
        SELECT
            aa.id AS assignment_id,
            aa.department_id,
            aa.department_name,
            aa.jurisdiction_id,
            aa.jurisdiction_name
        FROM annotated_assignments aa
        ORDER BY
            CASE aa.effective_status WHEN 'active' THEN 0 WHEN 'expired' THEN 1 ELSE 2 END,
            CASE aa.role WHEN 'admin' THEN 0 WHEN 'supervisor' THEN 1 ELSE 2 END,
            aa.updated_at DESC,
            aa.created_at DESC
        LIMIT 1
    ),
    hist AS (
        SELECT COALESCE(
            JSONB_AGG(
                JSONB_BUILD_OBJECT(
                    'id', spa.id,
                    'admin_user_id', spa.admin_user_id,
                    'assigned_role', spa.assigned_role,
                    'department_id', spa.department_id,
                    'action', spa.action,
                    'reason', spa.reason,
                    'created_at', spa.created_at
                )
                ORDER BY spa.created_at DESC
            ),
            '[]'::jsonb
        ) AS audit_history_json
        FROM (
            SELECT *
            FROM app.staff_provisioning_audit
            WHERE target_user_id = p_user_id
            ORDER BY created_at DESC
            LIMIT 50
        ) spa
    )
    SELECT
        u.id AS user_id,
        COALESCE(
            NULLIF(btrim(up.display_name), ''),
            split_part(COALESCE(u.email::text, ''), '@', 1),
            u.id::text
        ) AS display_name,
        COALESCE(u.email::text, '') AS email,
        CASE
            WHEN pa.user_id IS NOT NULL THEN 'Admin'
            WHEN COALESCE(a.total_assign_count, 0) > 0 THEN 'Officer'
            ELSE 'Citizen'
        END AS user_type,
        (pa.user_id IS NOT NULL) AS is_platform_admin,
        COALESCE(a.active_roles, ARRAY[]::text[]) AS staff_roles,
        pr.department_id,
        pr.department_name,
        pr.jurisdiction_id,
        pr.jurisdiction_name,
        COALESCE(a.active_departments, ARRAY[]::text[]) AS assigned_departments,
        COALESCE(a.active_count, 0) AS assignment_count,
        CASE
            WHEN u.email_confirmed_at IS NULL AND u.invited_at IS NOT NULL THEN 'Pending'
            WHEN COALESCE(a.active_count, 0) > 0 THEN 'Active'
            WHEN pa.user_id IS NOT NULL THEN 'Active'
            WHEN COALESCE(a.expired_count, 0) > 0 THEN 'Expired'
            WHEN COALESCE(a.total_assign_count, 0) > 0 THEN 'Inactive'
            ELSE 'Active'
        END AS status,
        pr.assignment_id,
        COALESCE(a.assignments_json, '[]'::jsonb) AS assignments_json,
        COALESCE(h.audit_history_json, '[]'::jsonb) AS audit_history_json,
        u.created_at
    FROM auth.users u
    LEFT JOIN app.user_profiles up ON up.id = u.id
    LEFT JOIN app.platform_admins pa ON pa.user_id = u.id AND pa.is_active = true
    LEFT JOIN agg a ON true
    LEFT JOIN primary_assign pr ON true
    LEFT JOIN hist h ON true
    WHERE u.id = p_user_id
    LIMIT 1;
END;
$$;

REVOKE ALL ON FUNCTION app.admin_get_person_detail(uuid) FROM PUBLIC;
DO $$
BEGIN
    IF EXISTS (SELECT 1 FROM pg_roles WHERE rolname = 'anon') THEN
        EXECUTE 'REVOKE ALL ON FUNCTION app.admin_get_person_detail(uuid) FROM anon';
    END IF;
    IF EXISTS (SELECT 1 FROM pg_roles WHERE rolname = 'authenticated') THEN
        EXECUTE 'GRANT EXECUTE ON FUNCTION app.admin_get_person_detail(uuid) TO authenticated';
    END IF;
END
$$;

-- =============================================================================
-- 5. Email Lookup for Duplicate-Invite Prevention
-- =============================================================================
CREATE OR REPLACE FUNCTION app.admin_find_user_by_email(p_email text)
RETURNS TABLE (
    user_id uuid,
    email text,
    is_pending boolean
)
LANGUAGE plpgsql
STABLE
SECURITY DEFINER
SET search_path = ''
AS $$
DECLARE
    v_email text := lower(btrim(COALESCE(p_email, '')));
BEGIN
    IF NOT app.admin_is_active() THEN
        RAISE EXCEPTION 'Active platform administrator access required.'
            USING ERRCODE = '42501';
    END IF;

    IF v_email = '' THEN
        RETURN;
    END IF;

    RETURN QUERY
    SELECT
        u.id AS user_id,
        COALESCE(u.email::text, '') AS email,
        (u.email_confirmed_at IS NULL AND u.invited_at IS NOT NULL) AS is_pending
    FROM auth.users u
    WHERE lower(COALESCE(u.email::text, '')) = v_email
    LIMIT 1;
END;
$$;

REVOKE ALL ON FUNCTION app.admin_find_user_by_email(text) FROM PUBLIC;
DO $$
BEGIN
    IF EXISTS (SELECT 1 FROM pg_roles WHERE rolname = 'anon') THEN
        EXECUTE 'REVOKE ALL ON FUNCTION app.admin_find_user_by_email(text) FROM anon';
    END IF;
    IF EXISTS (SELECT 1 FROM pg_roles WHERE rolname = 'authenticated') THEN
        EXECUTE 'GRANT EXECUTE ON FUNCTION app.admin_find_user_by_email(text) TO authenticated';
    END IF;
END
$$;

-- =============================================================================
-- 6. Real Unstaffed Scopes Query (from app.department_jurisdictions)
-- =============================================================================
CREATE OR REPLACE FUNCTION app.admin_get_unstaffed_scopes(p_limit int DEFAULT 50)
RETURNS TABLE (
    department_id uuid,
    department_name text,
    jurisdiction_id uuid,
    jurisdiction_name text,
    total_unstaffed bigint
)
LANGUAGE plpgsql
STABLE
SECURITY DEFINER
SET search_path = ''
AS $$
DECLARE
    v_limit int := GREATEST(1, LEAST(COALESCE(p_limit, 50), 200));
BEGIN
    IF NOT app.admin_is_active() THEN
        RAISE EXCEPTION 'Active platform administrator access required.'
            USING ERRCODE = '42501';
    END IF;

    RETURN QUERY
    WITH unstaffed AS (
        SELECT
            d.id AS department_id,
            d.department_name,
            j.id AS jurisdiction_id,
            j.name AS jurisdiction_name
        FROM app.department_jurisdictions dj
        JOIN app.departments d ON d.id = dj.department_id
        JOIN app.jurisdictions j ON j.id = dj.jurisdiction_id
        WHERE NOT EXISTS (
            SELECT 1
            FROM app.staff_assignments sa
            WHERE sa.department_id = dj.department_id
              AND sa.is_active = true
              AND (sa.expires_at IS NULL OR sa.expires_at > now())
              AND (sa.jurisdiction_id IS NULL OR sa.jurisdiction_id = dj.jurisdiction_id)
        )
    )
    SELECT
        u.department_id,
        u.department_name,
        u.jurisdiction_id,
        u.jurisdiction_name,
        COUNT(*) OVER() AS total_unstaffed
    FROM unstaffed u
    ORDER BY u.department_name ASC, u.jurisdiction_name ASC
    LIMIT v_limit;
END;
$$;

REVOKE ALL ON FUNCTION app.admin_get_unstaffed_scopes(int) FROM PUBLIC;
DO $$
BEGIN
    IF EXISTS (SELECT 1 FROM pg_roles WHERE rolname = 'anon') THEN
        EXECUTE 'REVOKE ALL ON FUNCTION app.admin_get_unstaffed_scopes(int) FROM anon';
    END IF;
    IF EXISTS (SELECT 1 FROM pg_roles WHERE rolname = 'authenticated') THEN
        EXECUTE 'GRANT EXECUTE ON FUNCTION app.admin_get_unstaffed_scopes(int) TO authenticated';
    END IF;
END
$$;

-- =============================================================================
-- 7. Hardened app.admin_appoint_officer (self-target, expiry, mapping, lock)
-- =============================================================================
CREATE OR REPLACE FUNCTION app.admin_appoint_officer(
    p_user_id uuid,
    p_source_department_id text,
    p_jurisdiction_code text,
    p_expires_at timestamptz
)
RETURNS uuid
LANGUAGE plpgsql
SECURITY DEFINER
SET search_path = ''
AS $$
DECLARE
    v_actor_id uuid;
    v_dept_id uuid;
    v_juris_id uuid;
    v_assignment_id uuid;
BEGIN
    v_actor_id := app.current_actor_id();
    IF NOT app.admin_is_active() THEN
        RAISE EXCEPTION 'Active platform administrator access required.'
            USING ERRCODE = '42501';
    END IF;

    IF p_user_id IS NULL THEN
        RAISE EXCEPTION 'Target user_id is required.' USING ERRCODE = '22023';
    END IF;

    IF p_user_id = v_actor_id THEN
        RAISE EXCEPTION 'Administrators cannot appoint or escalate their own staff access.'
            USING ERRCODE = '42501';
    END IF;

    IF p_expires_at IS NOT NULL AND p_expires_at <= now() THEN
        RAISE EXCEPTION 'Expiration timestamp must be in the future.'
            USING ERRCODE = '22023';
    END IF;

    IF p_jurisdiction_code IS NULL OR btrim(p_jurisdiction_code) = '' THEN
        RAISE EXCEPTION 'Officer appointment requires a valid jurisdiction_code.'
            USING ERRCODE = '22023';
    END IF;

    IF NOT EXISTS (SELECT 1 FROM auth.users WHERE id = p_user_id) THEN
        RAISE EXCEPTION 'Target user does not exist.' USING ERRCODE = 'P0002';
    END IF;

    SELECT id INTO v_dept_id
    FROM app.departments
    WHERE source_department_id = p_source_department_id;
    IF v_dept_id IS NULL THEN
        RAISE EXCEPTION 'Unknown department code: %', p_source_department_id
            USING ERRCODE = '22023';
    END IF;

    SELECT j.id INTO v_juris_id
    FROM app.jurisdictions j
    JOIN app.department_jurisdictions dj
      ON dj.jurisdiction_id = j.id
     AND dj.department_id = v_dept_id
    WHERE j.jurisdiction_code = p_jurisdiction_code;
    IF v_juris_id IS NULL THEN
        RAISE EXCEPTION 'Jurisdiction % is not mapped to department %.',
            p_jurisdiction_code, p_source_department_id
            USING ERRCODE = '22023';
    END IF;

    PERFORM pg_advisory_xact_lock(
        hashtext(p_user_id::text || ':' || v_dept_id::text)
    );

    -- Check for active, unexpired duplicate assignment.
    IF EXISTS (
        SELECT 1
        FROM app.staff_assignments sa
        WHERE sa.user_id = p_user_id
          AND sa.department_id = v_dept_id
          AND sa.jurisdiction_id = v_juris_id
          AND sa.role = 'officer'
          AND sa.is_active = true
          AND (sa.expires_at IS NULL OR sa.expires_at > now())
    ) THEN
        RAISE EXCEPTION 'User already has an active officer assignment for this department and jurisdiction.'
            USING ERRCODE = '23505';
    END IF;

    -- Deactivate any expired identical row so re-appointment succeeds cleanly without violating unique index.
    UPDATE app.staff_assignments
    SET is_active = false,
        updated_at = now()
    WHERE user_id = p_user_id
      AND department_id = v_dept_id
      AND jurisdiction_id = v_juris_id
      AND role = 'officer'
      AND is_active = true
      AND expires_at IS NOT NULL
      AND expires_at <= now();

    v_assignment_id := app.provision_staff_assignment(
        p_user_id,
        p_source_department_id,
        p_jurisdiction_code,
        'officer',
        v_actor_id
    );

    IF p_expires_at IS NOT NULL THEN
        UPDATE app.staff_assignments
        SET expires_at = p_expires_at,
            updated_at = now()
        WHERE id = v_assignment_id;
    END IF;

    RETURN v_assignment_id;
END;
$$;

-- Keep 3-argument signature delegating to hardened 4-argument function.
CREATE OR REPLACE FUNCTION app.admin_appoint_officer(
    p_user_id uuid,
    p_source_department_id text,
    p_jurisdiction_code text
)
RETURNS uuid
LANGUAGE sql
SECURITY DEFINER
SET search_path = ''
AS $$
    SELECT app.admin_appoint_officer(p_user_id, p_source_department_id, p_jurisdiction_code, NULL::timestamptz);
$$;

REVOKE ALL ON FUNCTION app.admin_appoint_officer(uuid, text, text, timestamptz) FROM PUBLIC;
REVOKE ALL ON FUNCTION app.admin_appoint_officer(uuid, text, text) FROM PUBLIC;
DO $$
BEGIN
    IF EXISTS (SELECT 1 FROM pg_roles WHERE rolname = 'anon') THEN
        EXECUTE 'REVOKE ALL ON FUNCTION app.admin_appoint_officer(uuid, text, text, timestamptz) FROM anon';
        EXECUTE 'REVOKE ALL ON FUNCTION app.admin_appoint_officer(uuid, text, text) FROM anon';
    END IF;
    IF EXISTS (SELECT 1 FROM pg_roles WHERE rolname = 'authenticated') THEN
        EXECUTE 'GRANT EXECUTE ON FUNCTION app.admin_appoint_officer(uuid, text, text, timestamptz) TO authenticated';
        EXECUTE 'GRANT EXECUTE ON FUNCTION app.admin_appoint_officer(uuid, text, text) TO authenticated';
    END IF;
END
$$;

-- =============================================================================
-- 8. Hardened app.admin_provision_staff_role (dept-admin scope, expiry, lock)
-- =============================================================================
CREATE OR REPLACE FUNCTION app.admin_provision_staff_role(
    p_target_user_id uuid,
    p_department_id uuid,
    p_jurisdiction_id uuid,
    p_role text,
    p_action text,
    p_expires_at timestamptz
)
RETURNS uuid
LANGUAGE plpgsql
SECURITY DEFINER
SET search_path = ''
AS $$
DECLARE
    v_actor_id uuid;
    v_is_plat_admin boolean;
    v_dept_code text;
    v_juris_code text;
    v_assignment_id uuid;
    v_target_rank int;
    v_max_rank int;
BEGIN
    v_actor_id := app.current_actor_id();
    IF v_actor_id IS NULL THEN
        RAISE EXCEPTION 'Authenticated administrator required.'
            USING ERRCODE = '42501';
    END IF;

    IF p_target_user_id IS NULL THEN
        RAISE EXCEPTION 'target_user_id is required.' USING ERRCODE = '22023';
    END IF;

    IF p_target_user_id = v_actor_id THEN
        RAISE EXCEPTION 'Administrators cannot modify their own staff assignments or escalate their own privileges.'
            USING ERRCODE = '42501';
    END IF;

    IF p_action NOT IN ('ASSIGN', 'REVOKE', 'PROMOTE', 'DEMOTE') THEN
        RAISE EXCEPTION 'Invalid provisioning action: %', p_action USING ERRCODE = '22023';
    END IF;

    IF p_department_id IS NULL THEN
        RAISE EXCEPTION 'Staff role provisioning requires department_id.' USING ERRCODE = '22023';
    END IF;

    v_is_plat_admin := app.admin_is_active();
    IF NOT v_is_plat_admin AND NOT EXISTS (
        SELECT 1
        FROM app.staff_assignments sa
        WHERE sa.user_id = v_actor_id
          AND sa.department_id = p_department_id
          AND sa.role = 'admin'
          AND sa.is_active = true
          AND (sa.expires_at IS NULL OR sa.expires_at > now())
    ) THEN
        RAISE EXCEPTION 'Active platform administrator or target-department admin access required.'
            USING ERRCODE = '42501';
    END IF;

    PERFORM pg_advisory_xact_lock(
        hashtext(p_target_user_id::text || ':' || p_department_id::text)
    );

    IF p_action = 'REVOKE' THEN
        WITH revoked AS (
            UPDATE app.staff_assignments
            SET is_active = false,
                updated_at = now()
            WHERE user_id = p_target_user_id
              AND department_id = p_department_id
              AND is_active = true
              AND (p_jurisdiction_id IS NULL OR jurisdiction_id = p_jurisdiction_id)
            RETURNING id
        )
        SELECT id INTO v_assignment_id
        FROM revoked
        ORDER BY id ASC
        LIMIT 1;

        IF v_assignment_id IS NULL THEN
            RAISE EXCEPTION 'No active staff assignment found for target user in the specified scope.'
                USING ERRCODE = 'P0002';
        END IF;

        RETURN v_assignment_id;
    END IF;

    IF p_expires_at IS NOT NULL AND p_expires_at <= now() THEN
        RAISE EXCEPTION 'Expiration timestamp must be in the future.'
            USING ERRCODE = '22023';
    END IF;

    IF p_role NOT IN ('officer', 'supervisor', 'admin') THEN
        RAISE EXCEPTION 'Invalid staff role: %', p_role USING ERRCODE = '22023';
    END IF;

    IF p_role = 'officer' AND p_jurisdiction_id IS NULL THEN
        RAISE EXCEPTION 'Officer role assignment requires jurisdiction_id.' USING ERRCODE = '22023';
    END IF;

    IF NOT EXISTS (SELECT 1 FROM auth.users WHERE id = p_target_user_id) THEN
        RAISE EXCEPTION 'Target user does not exist.' USING ERRCODE = 'P0002';
    END IF;

    SELECT source_department_id INTO v_dept_code
    FROM app.departments
    WHERE id = p_department_id;
    IF v_dept_code IS NULL THEN
        RAISE EXCEPTION 'Unknown department_id: %', p_department_id USING ERRCODE = '22023';
    END IF;

    IF p_jurisdiction_id IS NOT NULL THEN
        SELECT j.jurisdiction_code INTO v_juris_code
        FROM app.jurisdictions j
        JOIN app.department_jurisdictions dj
          ON dj.jurisdiction_id = j.id
         AND dj.department_id = p_department_id
        WHERE j.id = p_jurisdiction_id;
        IF v_juris_code IS NULL THEN
            RAISE EXCEPTION 'Jurisdiction is not mapped to the target department.'
                USING ERRCODE = '22023';
        END IF;
    END IF;

    v_target_rank := CASE p_role
        WHEN 'officer' THEN 1
        WHEN 'supervisor' THEN 2
        WHEN 'admin' THEN 3
        ELSE 0
    END;

    -- Lock rows in this target department only.
    PERFORM 1
    FROM app.staff_assignments sa
    WHERE sa.user_id = p_target_user_id
      AND sa.department_id = p_department_id
      AND sa.is_active = true
    FOR UPDATE;

    -- Evaluate only unexpired effective active roles.
    SELECT COALESCE(MAX(
        CASE sa.role
            WHEN 'officer' THEN 1
            WHEN 'supervisor' THEN 2
            WHEN 'admin' THEN 3
            ELSE 0
        END
    ), 0) INTO v_max_rank
    FROM app.staff_assignments sa
    WHERE sa.user_id = p_target_user_id
      AND sa.department_id = p_department_id
      AND sa.is_active = true
      AND (sa.expires_at IS NULL OR sa.expires_at > now());

    IF p_action = 'PROMOTE' THEN
        IF v_max_rank = 0 OR v_max_rank >= v_target_rank THEN
            RAISE EXCEPTION 'PROMOTE requires an existing active unexpired lower-tier assignment in the target department.'
                USING ERRCODE = '22023';
        END IF;

        UPDATE app.staff_assignments
        SET is_active = false,
            updated_at = now()
        WHERE user_id = p_target_user_id
          AND department_id = p_department_id
          AND is_active = true
          AND (
              (expires_at IS NOT NULL AND expires_at <= now())
              OR (
                  CASE role
                      WHEN 'officer' THEN 1
                      WHEN 'supervisor' THEN 2
                      WHEN 'admin' THEN 3
                      ELSE 0
                  END
              ) < v_target_rank
          );

    ELSIF p_action = 'DEMOTE' THEN
        IF v_max_rank <= v_target_rank THEN
            RAISE EXCEPTION 'DEMOTE requires an existing active unexpired higher-tier assignment in the target department.'
                USING ERRCODE = '22023';
        END IF;

        UPDATE app.staff_assignments
        SET is_active = false,
            updated_at = now()
        WHERE user_id = p_target_user_id
          AND department_id = p_department_id
          AND is_active = true
          AND (
              (expires_at IS NOT NULL AND expires_at <= now())
              OR (
                  CASE role
                      WHEN 'officer' THEN 1
                      WHEN 'supervisor' THEN 2
                      WHEN 'admin' THEN 3
                      ELSE 0
                  END
              ) > v_target_rank
          );

        SELECT sa.id INTO v_assignment_id
        FROM app.staff_assignments sa
        WHERE sa.user_id = p_target_user_id
          AND sa.department_id = p_department_id
          AND sa.role = p_role
          AND sa.is_active = true
          AND (sa.expires_at IS NULL OR sa.expires_at > now())
          AND sa.jurisdiction_id IS NOT DISTINCT FROM p_jurisdiction_id
        LIMIT 1;
        IF v_assignment_id IS NOT NULL THEN
            UPDATE app.staff_assignments
            SET expires_at = p_expires_at,
                updated_at = now()
            WHERE id = v_assignment_id;
            RETURN v_assignment_id;
        END IF;
    END IF;

    -- Deactivate any expired identical scope row before re-inserting.
    UPDATE app.staff_assignments
    SET is_active = false,
        updated_at = now()
    WHERE user_id = p_target_user_id
      AND department_id = p_department_id
      AND role = p_role
      AND jurisdiction_id IS NOT DISTINCT FROM p_jurisdiction_id
      AND is_active = true
      AND expires_at IS NOT NULL
      AND expires_at <= now();

    v_assignment_id := app.provision_staff_assignment(
        p_target_user_id,
        v_dept_code,
        v_juris_code,
        p_role,
        v_actor_id
    );

    IF p_expires_at IS NOT NULL THEN
        UPDATE app.staff_assignments
        SET expires_at = p_expires_at,
            updated_at = now()
        WHERE id = v_assignment_id;
    END IF;

    RETURN v_assignment_id;
END;
$$;

-- Keep 5-argument signature delegating cleanly.
CREATE OR REPLACE FUNCTION app.admin_provision_staff_role(
    p_target_user_id uuid,
    p_department_id uuid,
    p_jurisdiction_id uuid,
    p_role text,
    p_action text
)
RETURNS uuid
LANGUAGE sql
SECURITY DEFINER
SET search_path = ''
AS $$
    SELECT app.admin_provision_staff_role(
        p_target_user_id, p_department_id, p_jurisdiction_id, p_role, p_action, NULL::timestamptz
    );
$$;

REVOKE ALL ON FUNCTION app.admin_provision_staff_role(uuid, uuid, uuid, text, text, timestamptz) FROM PUBLIC;
REVOKE ALL ON FUNCTION app.admin_provision_staff_role(uuid, uuid, uuid, text, text) FROM PUBLIC;
DO $$
BEGIN
    IF EXISTS (SELECT 1 FROM pg_roles WHERE rolname = 'anon') THEN
        EXECUTE 'REVOKE ALL ON FUNCTION app.admin_provision_staff_role(uuid, uuid, uuid, text, text, timestamptz) FROM anon';
        EXECUTE 'REVOKE ALL ON FUNCTION app.admin_provision_staff_role(uuid, uuid, uuid, text, text) FROM anon';
    END IF;
    IF EXISTS (SELECT 1 FROM pg_roles WHERE rolname = 'authenticated') THEN
        EXECUTE 'GRANT EXECUTE ON FUNCTION app.admin_provision_staff_role(uuid, uuid, uuid, text, text, timestamptz) TO authenticated';
        EXECUTE 'GRANT EXECUTE ON FUNCTION app.admin_provision_staff_role(uuid, uuid, uuid, text, text) TO authenticated';
    END IF;
    IF EXISTS (SELECT 1 FROM pg_roles WHERE rolname = 'loksuno_service_worker') THEN
        EXECUTE 'GRANT EXECUTE ON FUNCTION app.admin_provision_staff_role(uuid, uuid, uuid, text, text, timestamptz) TO loksuno_service_worker';
        EXECUTE 'GRANT EXECUTE ON FUNCTION app.admin_provision_staff_role(uuid, uuid, uuid, text, text) TO loksuno_service_worker';
    END IF;
END
$$;
