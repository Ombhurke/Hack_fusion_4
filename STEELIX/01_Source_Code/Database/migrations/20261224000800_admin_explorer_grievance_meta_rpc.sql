-- Additive least-privilege RPC for Platform Admin Execution Explorer.
-- Exposes ONLY non-PII routing and safety metadata (tracking_ref, department_id,
-- is_sensitive, identity_hiding) strictly to verified platform administrators so
-- citizen-owned grievances display accurate tracking references and ALWAYS fail
-- closed on sensitivity/identity-hiding checks without widening raw grievance RLS.

CREATE OR REPLACE FUNCTION app.admin_get_grievance_trace_meta(p_grievance_ids uuid[])
RETURNS TABLE (
    grievance_id uuid,
    tracking_ref text,
    department_id uuid,
    is_sensitive boolean,
    identity_hiding boolean
)
LANGUAGE plpgsql
SECURITY DEFINER
SET search_path TO ''
AS $fn$
BEGIN
    IF NOT app.is_platform_admin(app.current_actor_id()) THEN
        RAISE EXCEPTION 'Platform administrator authority required.' USING ERRCODE = '42501';
    END IF;

    RETURN QUERY
    SELECT g.id, g.tracking_ref, g.department_id, g.is_sensitive, g.identity_hiding
    FROM app.grievances g
    WHERE g.id = ANY(p_grievance_ids);
END;
$fn$;

REVOKE ALL ON FUNCTION app.admin_get_grievance_trace_meta(uuid[]) FROM PUBLIC, anon;
GRANT EXECUTE ON FUNCTION app.admin_get_grievance_trace_meta(uuid[]) TO authenticated;
