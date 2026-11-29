-- Migration C1 (UNAPPLIED — requires DB-owner review & execution via SUPABASE_MIGRATION_DATABASE_URL)
-- Extends existing app.grievance_attachments (created in 20261127000500) for C1 evidence security,
-- size/MIME invariants, active-attachment indexing, and citizen soft-delete RLS.

ALTER TABLE app.grievance_attachments
    ADD COLUMN IF NOT EXISTS exif_stripped boolean NOT NULL DEFAULT false;

DO $$
BEGIN
    IF NOT EXISTS (
        SELECT 1 FROM pg_constraint
        WHERE conname = 'chk_grievance_attachments_max_10mb'
    ) THEN
        ALTER TABLE app.grievance_attachments
            ADD CONSTRAINT chk_grievance_attachments_max_10mb
            CHECK (file_size_bytes > 0 AND file_size_bytes <= 10485760);
    END IF;

    IF NOT EXISTS (
        SELECT 1 FROM pg_constraint
        WHERE conname = 'chk_grievance_attachments_allowed_mime'
    ) THEN
        ALTER TABLE app.grievance_attachments
            ADD CONSTRAINT chk_grievance_attachments_allowed_mime
            CHECK (
                verified_mime_type IS NULL
                OR verified_mime_type IN (
                    'image/jpeg',
                    'image/png',
                    'image/webp',
                    'application/pdf'
                )
            );
    END IF;
END
$$;

CREATE INDEX IF NOT EXISTS idx_grievance_attachments_grievance_active
    ON app.grievance_attachments (grievance_id, created_at DESC)
    WHERE deleted_at IS NULL;

-- Permit citizens to soft-delete their own attachments by setting deleted_at only.
GRANT UPDATE (deleted_at) ON app.grievance_attachments TO authenticated;

DROP POLICY IF EXISTS grievance_attachments_citizen_soft_delete ON app.grievance_attachments;
CREATE POLICY grievance_attachments_citizen_soft_delete ON app.grievance_attachments
    FOR UPDATE TO authenticated
    USING (
        uploaded_by = app.current_actor_id()
        AND deleted_at IS NULL
        AND EXISTS (
            SELECT 1 FROM app.grievances g
            WHERE g.id = app.grievance_attachments.grievance_id
              AND g.citizen_user_id = app.current_actor_id()
        )
    )
    WITH CHECK (
        uploaded_by = app.current_actor_id()
        AND deleted_at IS NOT NULL
        AND EXISTS (
            SELECT 1 FROM app.grievances g
            WHERE g.id = app.grievance_attachments.grievance_id
              AND g.citizen_user_id = app.current_actor_id()
        )
    );

-- =============================================================================
-- Rollback Reference (if migration must be reverted cleanly):
-- DROP POLICY IF EXISTS grievance_attachments_citizen_soft_delete ON app.grievance_attachments;
-- REVOKE UPDATE (deleted_at) ON app.grievance_attachments FROM authenticated;
-- DROP INDEX IF EXISTS app.idx_grievance_attachments_grievance_active;
-- ALTER TABLE app.grievance_attachments DROP CONSTRAINT IF EXISTS chk_grievance_attachments_allowed_mime;
-- ALTER TABLE app.grievance_attachments DROP CONSTRAINT IF EXISTS chk_grievance_attachments_max_10mb;
-- ALTER TABLE app.grievance_attachments DROP COLUMN IF EXISTS exif_stripped;
-- =============================================================================
