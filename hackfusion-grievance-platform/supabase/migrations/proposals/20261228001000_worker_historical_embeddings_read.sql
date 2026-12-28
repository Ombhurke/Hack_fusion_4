-- =============================================================================
-- REVIEW PROPOSAL ONLY — DO NOT APPLY WITHOUT OM'S APPROVAL
-- Narrow read-only grant allowing `loksuno_service_worker` to query non-sensitive
-- pgvector embeddings from `app.historical_embeddings` for Case Memory and
-- classification advisory retrieval.
-- Zero write access granted. Zero tables dropped. Sensitive/identity-hiding
-- rows remain excluded via JOIN against app.historical_grievances.
-- =============================================================================

BEGIN;

GRANT SELECT ON TABLE app.historical_embeddings TO loksuno_service_worker;

DROP POLICY IF EXISTS hist_embeddings_worker_nonsensitive_select ON app.historical_embeddings;
CREATE POLICY hist_embeddings_worker_nonsensitive_select
    ON app.historical_embeddings
    FOR SELECT
    TO loksuno_service_worker
    USING (
        current_setting('app.execution_context', true) = 'backend_worker'
        AND EXISTS (
            SELECT 1 FROM app.historical_grievances h
            WHERE h.grievance_id = historical_grievance_id
              AND h.sensitive = false
              AND h.identity_hiding = false
        )
    );

COMMIT;
