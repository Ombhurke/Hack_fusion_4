-- Owner-approved operational category routing policy (2026-12-30).
-- Separates urgent operational hazards (Bucket A) and personal-record service cases
-- (Bucket B) from truly confidential / safety / retaliation cases (Bucket C).
--
-- Keeps all PostgreSQL RLS policies on app.grievances completely unchanged.
-- Paired with OPERATIONAL_CATEGORY_POLICY_OVERRIDES in backend/app/services/policy_update_service.py
-- so future V2-V4 policy syncs never revert Bucket A/B back to admin-only lock.

BEGIN;

-- Bucket A: Urgent operational hazards -> officer-first, high/critical priority, short SLA, no auto-close
UPDATE app.category_master AS cm
SET
  sensitive = false,
  identity_hiding = false,
  auto_resolution_allowed = false,
  default_priority = v.default_priority,
  sla_days = v.sla_days,
  updated_at = now()
FROM (
  VALUES
    ('C005', 'HIGH',     2),
    ('C010', 'CRITICAL', 1),
    ('C012', 'HIGH',     2),
    ('C043', 'HIGH',     1),
    ('C036', 'HIGH',     2),
    ('C046', 'HIGH',     2),
    ('C020', 'HIGH',     3),
    ('C040', 'HIGH',     2)
) AS v(category_id, default_priority, sla_days)
WHERE cm.category_id = v.category_id;

-- Bucket B: Ration / personal record cases -> officer works fast, citizen identity stays hidden
UPDATE app.category_master
SET
  sensitive = false,
  identity_hiding = true,
  auto_resolution_allowed = false,
  updated_at = now()
WHERE category_id IN ('C025', 'C049');

-- Backfill open non-terminal Bucket A grievances (including C005 cases)
UPDATE app.grievances
SET
  is_sensitive = false,
  identity_hiding = false,
  auto_resolution_allowed = false,
  updated_at = now()
WHERE category_id IN ('C005', 'C010', 'C012', 'C043', 'C036', 'C046', 'C020', 'C040')
  AND status NOT IN ('RESOLVED', 'CLOSED')
  AND (is_sensitive = true OR identity_hiding = true);

-- Backfill open non-terminal Bucket B grievances
UPDATE app.grievances
SET
  is_sensitive = false,
  identity_hiding = true,
  auto_resolution_allowed = false,
  updated_at = now()
WHERE category_id IN ('C025', 'C049')
  AND status NOT IN ('RESOLVED', 'CLOSED')
  AND is_sensitive = true;

COMMIT;
