-- =============================================================================
-- LokSuno Nyaya — Minimal least-privilege SELECT grants for RLS-protected tables
-- RLS policies remain strictly enforced (FORCE ROW LEVEL SECURITY on all tables).
-- Zero DDL/INSERT/UPDATE/DELETE grants given to `authenticated`.
-- =============================================================================

GRANT SELECT ON app.nyaya_protected_cases TO authenticated;
GRANT SELECT ON app.nyaya_case_status_history TO authenticated;
GRANT SELECT ON app.nyaya_protected_review_queue TO authenticated;
GRANT SELECT ON app.nyaya_private_case_notes TO authenticated;
GRANT SELECT ON app.nyaya_referral_partners TO authenticated;
GRANT SELECT ON app.nyaya_legal_sources TO authenticated;
GRANT SELECT ON app.nyaya_recommendations TO authenticated;
GRANT SELECT ON app.nyaya_referrals TO authenticated;
GRANT SELECT ON app.nyaya_citizen_responses TO authenticated;
GRANT SELECT ON app.nyaya_appeal_requests TO authenticated;
