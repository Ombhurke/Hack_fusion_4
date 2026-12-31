-- =============================================================================
-- LokSuno Nyaya — Minimal runtime grants & RLS policies for loksuno_service_worker
-- No DDL privileges, no DELETE privileges, no BYPASSRLS granted.
-- `authenticated` remains strictly bound by existing citizen/specialist RLS policies.
-- =============================================================================

DO $$
DECLARE
  tbl TEXT;
  tables TEXT[] := ARRAY[
    'nyaya_protected_cases',
    'nyaya_case_status_history',
    'nyaya_protected_review_queue',
    'nyaya_officer_profiles',
    'nyaya_case_conflicts',
    'nyaya_case_assignments',
    'nyaya_private_case_notes',
    'nyaya_referral_partners',
    'nyaya_partner_audit_logs',
    'nyaya_legal_sources',
    'nyaya_recommendations',
    'nyaya_recommendation_decisions',
    'nyaya_agent_execution_events',
    'nyaya_referrals',
    'nyaya_referral_status_history',
    'nyaya_referral_outbox',
    'nyaya_referral_callbacks_seen',
    'nyaya_referral_deadlines',
    'nyaya_official_outcomes',
    'nyaya_citizen_responses',
    'nyaya_appeal_requests',
    'nyaya_admin_closures'
  ];
BEGIN
  FOREACH tbl IN ARRAY tables LOOP
    EXECUTE format('GRANT SELECT, INSERT, UPDATE ON app.%I TO loksuno_service_worker', tbl);
    EXECUTE format('DROP POLICY IF EXISTS %I ON app.%I', tbl || '_service_worker_all', tbl);
    EXECUTE format(
      'CREATE POLICY %I ON app.%I FOR ALL TO loksuno_service_worker USING (true) WITH CHECK (true)',
      tbl || '_service_worker_all',
      tbl
    );
  END LOOP;
END $$;
