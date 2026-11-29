-- Storage RLS Policies for Private Bucket `grievance-evidence` (UNAPPLIED)
-- Run via Supabase Dashboard SQL Editor as Project Owner AFTER manually creating
-- private bucket `grievance-evidence` (10 MB limit; image/jpeg, image/png, image/webp, application/pdf).
--
-- Object key convention enforced:
--   {user_id}/{grievance_id}/{uuid}.{ext}
-- Policies enforce BOTH:
--   1. Folder segment [1] equals auth.uid()::text
--   2. Folder segment [2] matches a row in app.grievances owned by auth.uid()

DROP POLICY IF EXISTS c1_evidence_owner_insert ON storage.objects;
CREATE POLICY c1_evidence_owner_insert
ON storage.objects
FOR INSERT
TO authenticated
WITH CHECK (
    bucket_id = 'grievance-evidence'
    AND (storage.foldername(name))[1] = auth.uid()::text
    AND array_length(storage.foldername(name), 1) = 2
    AND EXISTS (
        SELECT 1
        FROM app.grievances g
        WHERE g.id::text = (storage.foldername(name))[2]
          AND g.citizen_user_id = auth.uid()
    )
);

DROP POLICY IF EXISTS c1_evidence_owner_or_assigned_select ON storage.objects;
CREATE POLICY c1_evidence_owner_or_assigned_select
ON storage.objects
FOR SELECT
TO authenticated
USING (
    bucket_id = 'grievance-evidence'
    AND array_length(storage.foldername(name), 1) = 2
    AND EXISTS (
        SELECT 1
        FROM app.grievances g
        WHERE g.id::text = (storage.foldername(name))[2]
          AND (
              (
                  (storage.foldername(name))[1] = auth.uid()::text
                  AND g.citizen_user_id = auth.uid()
              )
              OR g.assigned_officer_id = auth.uid()
          )
    )
);

DROP POLICY IF EXISTS c1_evidence_owner_delete ON storage.objects;
CREATE POLICY c1_evidence_owner_delete
ON storage.objects
FOR DELETE
TO authenticated
USING (
    bucket_id = 'grievance-evidence'
    AND (storage.foldername(name))[1] = auth.uid()::text
    AND array_length(storage.foldername(name), 1) = 2
    AND EXISTS (
        SELECT 1
        FROM app.grievances g
        WHERE g.id::text = (storage.foldername(name))[2]
          AND g.citizen_user_id = auth.uid()
    )
);

-- =============================================================================
-- Rollback Reference:
-- DROP POLICY IF EXISTS c1_evidence_owner_delete ON storage.objects;
-- DROP POLICY IF EXISTS c1_evidence_owner_or_assigned_select ON storage.objects;
-- DROP POLICY IF EXISTS c1_evidence_owner_insert ON storage.objects;
-- =============================================================================
