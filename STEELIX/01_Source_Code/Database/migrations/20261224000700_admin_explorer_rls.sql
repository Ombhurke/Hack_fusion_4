-- Additive read-only RLS migration for Platform Admin Execution Explorer.
-- Allows verified platform administrators (app.is_platform_admin(app.current_actor_id()))
-- to read persisted workflow_runs, department_ai_runs, and execution_events without
-- widening mutation rights, anon access, or citizen/officer cross-department visibility.

DROP POLICY IF EXISTS dept_ai_runs_platform_admin_select ON app.department_ai_runs;
CREATE POLICY dept_ai_runs_platform_admin_select
    ON app.department_ai_runs
    FOR SELECT
    TO authenticated
    USING (app.is_platform_admin(app.current_actor_id()));

DROP POLICY IF EXISTS workflow_runs_platform_admin_select ON app.workflow_runs;
CREATE POLICY workflow_runs_platform_admin_select
    ON app.workflow_runs
    FOR SELECT
    TO authenticated
    USING (app.is_platform_admin(app.current_actor_id()));

DROP POLICY IF EXISTS execution_events_platform_admin_select ON app.execution_events;
CREATE POLICY execution_events_platform_admin_select
    ON app.execution_events
    FOR SELECT
    TO authenticated
    USING (app.is_platform_admin(app.current_actor_id()));
