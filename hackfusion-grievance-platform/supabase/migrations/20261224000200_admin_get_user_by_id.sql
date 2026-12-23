-- Local additive migration (NOT applied to hosted Supabase).
-- Supports direct authorized single-user lookup for /admin/people/:userId (F10-09a).

CREATE OR REPLACE FUNCTION app.admin_get_user_by_id(
    p_user_id uuid
)
RETURNS TABLE (
    user_id uuid,
    display_name text,
    email text,
    user_type text,
    department_id uuid,
    department_name text,
    jurisdiction_id uuid,
    jurisdiction_name text,
    status text,
    assignment_id uuid,
    created_at timestamptz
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
    WITH staff_row AS (
        SELECT DISTINCT ON (sa.user_id)
            sa.id AS assignment_id,
            sa.user_id,
            sa.role,
            sa.department_id,
            sa.jurisdiction_id,
            sa.is_active AS staff_active,
            sa.updated_at AS assignment_updated_at
        FROM app.staff_assignments sa
        WHERE sa.user_id = p_user_id
          AND sa.role IN ('officer', 'supervisor', 'admin')
        ORDER BY
            sa.user_id,
            sa.is_active DESC,
            CASE sa.role WHEN 'admin' THEN 3 WHEN 'supervisor' THEN 2 ELSE 1 END DESC,
            sa.updated_at DESC,
            sa.created_at DESC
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
            WHEN sr.assignment_id IS NOT NULL THEN 'Officer'
            ELSE 'Citizen'
        END AS user_type,
        sr.department_id,
        d.department_name,
        sr.jurisdiction_id,
        j.name AS jurisdiction_name,
        CASE
            WHEN u.email_confirmed_at IS NULL AND u.invited_at IS NOT NULL THEN 'Pending'
            WHEN sr.assignment_id IS NOT NULL AND sr.staff_active = true THEN 'Active'
            WHEN sr.assignment_id IS NOT NULL AND sr.staff_active = false THEN 'Inactive'
            ELSE 'Active'
        END AS status,
        sr.assignment_id,
        u.created_at
    FROM auth.users u
    LEFT JOIN app.user_profiles up ON up.id = u.id
    LEFT JOIN app.platform_admins pa ON pa.user_id = u.id AND pa.is_active = true
    LEFT JOIN staff_row sr ON sr.user_id = u.id
    LEFT JOIN app.departments d ON d.id = sr.department_id
    LEFT JOIN app.jurisdictions j ON j.id = sr.jurisdiction_id
    WHERE u.id = p_user_id
    LIMIT 1;
END;
$$;

REVOKE ALL ON FUNCTION app.admin_get_user_by_id(uuid) FROM PUBLIC;
GRANT EXECUTE ON FUNCTION app.admin_get_user_by_id(uuid) TO authenticated;
