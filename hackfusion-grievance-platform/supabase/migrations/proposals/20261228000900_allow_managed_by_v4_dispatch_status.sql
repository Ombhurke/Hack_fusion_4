-- =============================================================================
-- REVIEW PROPOSAL ONLY — DO NOT APPLY WITHOUT OM'S APPROVAL
-- Fixes live CheckViolation on LS-2026-CA9F0DFD (attempts 1, 3, and 5):
--   20261228000400 updated app.dispatch_grievance_to_department_employee_in_tx
--   to return dispatch_status = 'MANAGED_BY_V4_WORKFLOW', which
--   app.record_grievance_triage_result writes into app.grievance_triage_runs.
--   The existing CHECK constraint rejects 'MANAGED_BY_V4_WORKFLOW'.
--
-- Purely additive constraint widening. Zero data modified, zero rows dropped.
-- =============================================================================

BEGIN;

ALTER TABLE app.grievance_triage_runs
    DROP CONSTRAINT IF EXISTS grievance_triage_runs_dispatch_status_check;

ALTER TABLE app.grievance_triage_runs
    ADD CONSTRAINT grievance_triage_runs_dispatch_status_check
    CHECK (
        dispatch_status = ANY (ARRAY[
            'NOT_ELIGIBLE'::text,
            'DISPATCHED_TO_EMPLOYEE'::text,
            'MANAGED_BY_V4_WORKFLOW'::text,
            'EMPLOYEE_MISSING'::text,
            'EMPLOYEE_UNPUBLISHED'::text,
            'EMPLOYEE_PAUSED'::text,
            'EMPLOYEE_SCOPE_MISMATCH'::text,
            'FAILED'::text
        ])
    );

COMMIT;
