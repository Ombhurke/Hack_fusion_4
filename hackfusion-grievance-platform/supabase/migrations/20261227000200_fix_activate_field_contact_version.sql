-- Forward additive fix: qualify table aliases inside
-- app.activate_field_contact_document_version(uuid) so RETURNS TABLE OUT
-- parameter `document_id` does not collide with column references.
-- Also preserves all existing authorization, validation, and atomic swap logic.

CREATE OR REPLACE FUNCTION app.activate_field_contact_document_version(p_version_id uuid)
RETURNS TABLE (
    document_id uuid,
    version_id uuid,
    version_number integer,
    active_contacts integer,
    superseded_versions integer,
    flagged_tasks integer
)
LANGUAGE plpgsql
SECURITY DEFINER
SET search_path TO ''
AS $fn$
DECLARE
    v_actor uuid := app.current_actor_id();
    v_ver app.field_contact_document_versions%ROWTYPE;
    v_doc app.field_contact_documents%ROWTYPE;
    v_superseded integer := 0;
    v_active_cnt integer := 0;
    v_flagged integer := 0;
BEGIN
    IF v_actor IS NULL THEN
        RAISE EXCEPTION 'Authenticated actor claim required.' USING ERRCODE = '42501';
    END IF;

    SELECT ver.* INTO v_ver
    FROM app.field_contact_document_versions ver
    WHERE ver.id = p_version_id
    FOR UPDATE;
    IF NOT FOUND THEN
        RAISE EXCEPTION 'Contact document version not found.' USING ERRCODE = 'P0002';
    END IF;

    SELECT doc.* INTO v_doc
    FROM app.field_contact_documents doc
    WHERE doc.id = v_ver.document_id
    FOR UPDATE;

    IF NOT app.is_platform_admin(v_actor)
       AND NOT EXISTS (
           SELECT 1 FROM app.staff_assignments sa
           WHERE sa.user_id = v_actor
             AND sa.is_active = true
             AND (sa.expires_at IS NULL OR sa.expires_at > now())
             AND sa.role IN ('officer', 'supervisor', 'admin')
             AND sa.department_id = v_ver.department_id
       ) THEN
        RAISE EXCEPTION 'Not authorized to activate contacts for this department.' USING ERRCODE = '42501';
    END IF;

    IF v_ver.status = 'rejected' THEN
        RAISE EXCEPTION 'Cannot activate a rejected document version.' USING ERRCODE = '22023';
    END IF;

    -- Require at least one valid email contact before atomic swap
    SELECT COUNT(*)::int INTO v_active_cnt
    FROM app.field_contacts fc
    WHERE fc.document_version_id = p_version_id
      AND fc.email_valid = true;
    IF v_active_cnt = 0 THEN
        RAISE EXCEPTION 'Cannot activate version with zero valid contact emails.' USING ERRCODE = '22023';
    END IF;

    -- Supersede previous active versions for this document atomically
    UPDATE app.field_contact_document_versions ver
    SET status = 'superseded'
    WHERE ver.document_id = v_ver.document_id
      AND ver.status = 'active'
      AND ver.id <> p_version_id;
    GET DIAGNOSTICS v_superseded = ROW_COUNT;

    UPDATE app.field_contacts fc
    SET is_active = false
    WHERE fc.document_id = v_ver.document_id
      AND fc.is_active = true
      AND fc.document_version_id <> p_version_id;

    UPDATE app.field_contact_document_versions ver
    SET status = 'active',
        approved_by = v_actor,
        approved_at = now()
    WHERE ver.id = p_version_id;

    UPDATE app.field_contacts fc
    SET is_active = (fc.email_valid = true)
    WHERE fc.document_version_id = p_version_id;

    UPDATE app.field_contact_documents doc
    SET active_version_id = p_version_id,
        updated_at = now()
    WHERE doc.id = v_ver.document_id;

    -- Flag unsent tasks whose snapshot email is no longer present in the new active version
    UPDATE app.field_work_tasks t
    SET needs_recipient_review = true,
        updated_at = now()
    WHERE t.department_id = v_ver.department_id
      AND t.workflow_state IN ('WAITING_HUMAN_ACTION', 'WAITING_APPROVAL', 'BLOCKED')
      AND t.contact_email_snapshot IS NOT NULL
      AND NOT EXISTS (
          SELECT 1 FROM app.field_contacts fc
          WHERE fc.department_id = v_ver.department_id
            AND fc.is_active = true
            AND lower(fc.email) = lower(t.contact_email_snapshot)
      );
    GET DIAGNOSTICS v_flagged = ROW_COUNT;

    RETURN QUERY SELECT
        v_doc.id, p_version_id, v_ver.version_number, v_active_cnt, v_superseded, v_flagged;
END;
$fn$;

REVOKE ALL ON FUNCTION app.activate_field_contact_document_version(uuid) FROM PUBLIC, anon;
GRANT EXECUTE ON FUNCTION app.activate_field_contact_document_version(uuid) TO authenticated;
