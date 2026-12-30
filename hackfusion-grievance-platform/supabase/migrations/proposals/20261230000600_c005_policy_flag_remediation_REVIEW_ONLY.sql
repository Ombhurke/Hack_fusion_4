-- REVIEW-ONLY REMEDIATION SQL — DO NOT APPLY WITHOUT EXPLICIT APPROVAL.
-- Verified live read-only drift on hosted Supabase (derkqrxjvjwyhkpbugsf) on 2026-12-30:
--   * Official HackFusion V2, V3, and V4 grievance_category_master.csv ALL define:
--       C005 (Water quality concern): sensitive=true, identity_hiding=true, auto_resolution_allowed=false
--   * Live app.category_master currently has:
--       C005: sensitive=false, identity_hiding=false, auto_resolution_allowed=false
--   * Two live C005 grievances currently have is_sensitive=false, identity_hiding=false:
--       LS-2026-8ACBA555 (TRIAGE_PENDING, version=2, broad_locality exposed)
--       LS-2026-2E923ED8 (IN_PROGRESS, version=5, broad_locality exposed)
--   * Per HackFusion_Policy_Updates/README.txt, local_rules.csv require_review=false
--     CANNOT remove master category protections.
--
-- Scope: Restores official C005 protection flags on app.category_master and upgrades
--        affected open/in-progress C005 rows in app.grievances without resetting SLA
--        or deleting any rows. Review whether broad_locality should also be nulled/masked
--        on those two rows before executing.

BEGIN;

-- 1. Restore official V2-V4 master policy flags for C005
UPDATE app.category_master
SET sensitive = true,
    identity_hiding = true,
    auto_resolution_allowed = false,
    updated_at = now()
WHERE category_id = 'C005'
  AND (
      sensitive IS DISTINCT FROM true
      OR identity_hiding IS DISTINCT FROM true
      OR auto_resolution_allowed IS DISTINCT FROM false
  );

-- 2. Upgrade drifted live C005 grievance rows (strictly monotonic protection upgrade)
UPDATE app.grievances
SET is_sensitive = true,
    identity_hiding = true,
    updated_at = now()
WHERE category_id = 'C005'
  AND (is_sensitive IS DISTINCT FROM true OR identity_hiding IS DISTINCT FROM true);

-- Optional review step (uncomment ONLY after Om reviews exact rows LS-2026-8ACBA555 & LS-2026-2E923ED8):
-- UPDATE app.grievances
-- SET broad_locality = NULL
-- WHERE category_id = 'C005' AND broad_locality IS NOT NULL;

-- 3. Post-check (expected: C005 master T/T/F and 0 drifted grievances across ALL categories)
-- SELECT category_id, sensitive, identity_hiding, auto_resolution_allowed
-- FROM app.category_master WHERE category_id = 'C005';
--
-- SELECT g.tracking_ref, g.category_id, g.is_sensitive, cm.sensitive, g.identity_hiding, cm.identity_hiding
-- FROM app.grievances g
-- JOIN app.category_master cm ON cm.category_id = g.category_id
-- WHERE (cm.sensitive = true AND g.is_sensitive = false)
--    OR (cm.identity_hiding = true AND g.identity_hiding = false);

COMMIT;
