-- =============================================================================
-- REVIEW PROPOSAL ONLY — DO NOT APPLY WITHOUT OM'S APPROVAL
-- Narrowly scoped worker permissions for:
--   1. app.historical_grievances (READ-ONLY, non-sensitive synthetic reference only)
--   2. app.sla_escalations (SELECT + INSERT only for existing grievances; NO UPDATE/DELETE)
--
-- Preserves RLS, FORCE RLS, department isolation, and zero unrestricted writes.
-- Note: app.historical_grievances has 800 synthetic non-PII reference rows.
--       Sensitive/identity-hiding rows remain excluded from worker SELECT.
-- =============================================================================

BEGIN;

-- 1. Historical retrieval (SELECT only; excludes sensitive & identity-hiding rows)
GRANT SELECT ON TABLE app.historical_grievances TO loksuno_service_worker;

DROP POLICY IF EXISTS hist_grievances_worker_nonsensitive_select ON app.historical_grievances;
CREATE POLICY hist_grievances_worker_nonsensitive_select
    ON app.historical_grievances
    FOR SELECT
    TO loksuno_service_worker
    USING (
        current_setting('app.execution_context', true) = 'backend_worker'
        AND sensitive = false
        AND identity_hiding = false
    );

-- 2. SLA escalation idempotent inserts (SELECT + INSERT only; bound to real grievance)
GRANT SELECT, INSERT ON TABLE app.sla_escalations TO loksuno_service_worker;

DROP POLICY IF EXISTS sla_escalations_worker_select ON app.sla_escalations;
CREATE POLICY sla_escalations_worker_select
    ON app.sla_escalations
    FOR SELECT
    TO loksuno_service_worker
    USING (
        current_setting('app.execution_context', true) = 'backend_worker'
        AND EXISTS (
            SELECT 1 FROM app.grievances g
            WHERE g.id = grievance_id
        )
    );

DROP POLICY IF EXISTS sla_escalations_worker_insert ON app.sla_escalations;
CREATE POLICY sla_escalations_worker_insert
    ON app.sla_escalations
    FOR INSERT
    TO loksuno_service_worker
    WITH CHECK (
        current_setting('app.execution_context', true) = 'backend_worker'
        AND EXISTS (
            SELECT 1 FROM app.grievances g
            WHERE g.id = grievance_id
        )
    );

COMMIT;
