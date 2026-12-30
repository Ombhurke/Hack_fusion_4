-- Category policy update explicitly approved by the project owner:
-- Water Supply / Water quality concern (C005) is treated as a standard
-- operational water grievance (no longer blocked behind admin-only sensitive RLS).
-- All RLS policies remain completely unchanged for genuinely sensitive categories.

UPDATE app.category_master
SET
  sensitive = false,
  identity_hiding = false
WHERE category_id = 'C005'
  AND (sensitive = true OR identity_hiding = true);

UPDATE app.grievances
SET
  is_sensitive = false,
  identity_hiding = false,
  updated_at = now()
WHERE category_id = 'C005'
  AND (is_sensitive = true OR identity_hiding = true);
