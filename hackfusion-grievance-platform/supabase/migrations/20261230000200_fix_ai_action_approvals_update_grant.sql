-- Let officers decide AI approval requests on a database built from these migrations.
--
-- Root cause:
-- decide_and_execute_approval() locks the request with SELECT ... FOR UPDATE and then records the
-- outcome. PostgreSQL requires UPDATE privilege for both. Policy `ai_action_approvals_staff_update`
-- exists, but 20261204000200 granted `authenticated` only SELECT, so every decision fails with
-- SQLSTATE 42501. The hosted database already has a table-wide UPDATE grant that no migration
-- contains, so this file changes nothing there.
--
-- Least-privilege fix:
-- Only the outcome columns. The requested action, its digest, target, case version and expiry stay
-- read-only for `authenticated`, and the policy still limits rows to authorised staff.

BEGIN;

GRANT UPDATE (status, decision_note, updated_at, executed_at, execution_result)
    ON TABLE app.ai_action_approvals TO authenticated;

COMMIT;
