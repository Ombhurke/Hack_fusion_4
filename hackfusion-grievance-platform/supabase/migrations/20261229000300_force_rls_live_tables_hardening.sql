-- UNAPPLIED LOCAL MIGRATION — DO NOT APPLY TO HOSTED SUPABASE WITHOUT ISOLATED REGRESSION PASS.
--
-- Version: 20261229000300 (Phase 1B — split cleanly from Phase 1A so bulk FORCE RLS can be
--   rehearsed and verified independently in an isolated PostgreSQL clone first).
--
-- Depends on:
--   20261229000200_production_comms_rls_and_outbox_hardening.sql
--
-- Pre-apply isolated test matrix required before hosted rollout:
--   1. anon: denied on all 28 tables.
--   2. authenticated (citizen A vs citizen B): own rows only on disputes/messages/feedback/verifications.
--   3. authenticated (officer dept X vs dept Y): dept-scoped isolation on work_orders,
--      contractor_assignments, field_contacts, field_visit_schedules, field_work_tasks.
--   4. loksuno_service_worker WITH app.execution_context='backend_worker': permitted where expected.
--   5. loksuno_service_worker WITHOUT app.execution_context='backend_worker': denied.
--   6. Verify triggers trg_c9_dispute_immutable, trg_grievance_message_immutable,
--      trg_validate_c9_feedback_eligibility continue passing under FORCE RLS.
--
-- Live audit notes (2026-12-29) — pre-existing grant/policy observations (NOT weakened here):
--   - public_rate_limits & public_security_events: intentionally deny-all dormant (handled in 1A).
--   - citizen_contact_verifications: auth=- (worker-only) despite self_select policy.
--   - execution_trace_shares, field_contact_documents, field_contact_document_versions:
--     worker has SIUD grant with no worker policy (remains denied by RLS).
--   - public_policy_*: zero role grants despite authenticated policies (pending activation).
--   - grievance_disputes / messages / feedback / priority_decisions / report_export_jobs:
--     worker=- (citizen/staff only).

DO $$
DECLARE
    tbl text;
BEGIN
    FOREACH tbl IN ARRAY ARRAY[
        'app.citizen_contact_verifications',
        'app.contractor_assignments',
        'app.contractor_communication_logs',
        'app.contractor_completion_evidence',
        'app.execution_trace_shares',
        'app.field_contact_document_versions',
        'app.field_contact_documents',
        'app.field_contacts',
        'app.field_visit_schedule_history',
        'app.field_visit_schedules',
        'app.field_work_communications',
        'app.field_work_tasks',
        'app.grievance_disputes',
        'app.grievance_messages',
        'app.grievance_priority_decisions',
        'app.grievance_resolution_feedback',
        'app.public_policy_knowledge_versions',
        'app.public_policy_notifications',
        'app.public_policy_review_items',
        'app.public_policy_sources',
        'app.public_policy_subscribers',
        'app.public_rate_limit_windows',
        'app.public_rate_limits',
        'app.public_safety_assets',
        'app.public_security_events',
        'app.report_export_jobs',
        'app.work_order_history',
        'app.work_orders'
    ] LOOP
        IF to_regclass(tbl) IS NOT NULL THEN
            EXECUTE format('ALTER TABLE %s ENABLE ROW LEVEL SECURITY', tbl);
            EXECUTE format('ALTER TABLE %s FORCE ROW LEVEL SECURITY', tbl);
        END IF;
    END LOOP;
END
$$;
