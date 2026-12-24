-- Additive Migration: Durable human-in-the-loop field tasks (Phase 2),
-- document-driven versioned field contact directory (Phase 3), and
-- fieldwork communication/reply correlation receipts (Phases 4-5).
-- Preserves all existing citizen/officer/admin/AI tables and policies.

-- 1. Field Contact Documents & Immutable Versions (Phase 3)
CREATE TABLE IF NOT EXISTS app.field_contact_documents (
    id uuid PRIMARY KEY DEFAULT gen_random_uuid(),
    department_id uuid NOT NULL REFERENCES app.departments(id) ON DELETE CASCADE,
    scope_kind text NOT NULL DEFAULT 'department_shared'
        CHECK (scope_kind IN ('department_shared', 'officer_private')),
    owner_user_id uuid NULL REFERENCES auth.users(id) ON DELETE SET NULL,
    display_name text NOT NULL CHECK (length(TRIM(BOTH FROM display_name)) BETWEEN 2 AND 160),
    active_version_id uuid NULL,
    created_by uuid NOT NULL REFERENCES auth.users(id) ON DELETE RESTRICT,
    created_at timestamptz NOT NULL DEFAULT now(),
    updated_at timestamptz NOT NULL DEFAULT now()
);

CREATE TABLE IF NOT EXISTS app.field_contact_document_versions (
    id uuid PRIMARY KEY DEFAULT gen_random_uuid(),
    document_id uuid NOT NULL REFERENCES app.field_contact_documents(id) ON DELETE CASCADE,
    department_id uuid NOT NULL REFERENCES app.departments(id) ON DELETE CASCADE,
    version_number integer NOT NULL CHECK (version_number >= 1),
    status text NOT NULL DEFAULT 'preview'
        CHECK (status IN ('preview', 'active', 'superseded', 'rejected')),
    original_filename text NOT NULL CHECK (length(original_filename) BETWEEN 1 AND 260),
    mime_type text NOT NULL,
    file_size_bytes integer NOT NULL CHECK (file_size_bytes > 0 AND file_size_bytes <= 15728640),
    sha256_checksum text NOT NULL CHECK (length(sha256_checksum) = 64),
    storage_ref text NULL,
    sheets_summary_json jsonb NOT NULL DEFAULT '[]'::jsonb,
    mapping_json jsonb NOT NULL DEFAULT '{}'::jsonb,
    diff_summary_json jsonb NOT NULL DEFAULT '{}'::jsonb,
    row_count integer NOT NULL DEFAULT 0 CHECK (row_count >= 0),
    valid_contact_count integer NOT NULL DEFAULT 0 CHECK (valid_contact_count >= 0),
    invalid_row_count integer NOT NULL DEFAULT 0 CHECK (invalid_row_count >= 0),
    duplicate_count integer NOT NULL DEFAULT 0 CHECK (duplicate_count >= 0),
    conflict_count integer NOT NULL DEFAULT 0 CHECK (conflict_count >= 0),
    uploaded_by uuid NOT NULL REFERENCES auth.users(id) ON DELETE RESTRICT,
    approved_by uuid NULL REFERENCES auth.users(id) ON DELETE SET NULL,
    approved_at timestamptz NULL,
    created_at timestamptz NOT NULL DEFAULT now(),
    UNIQUE (document_id, version_number)
);

CREATE INDEX IF NOT EXISTS idx_field_contact_doc_versions_dept_status
    ON app.field_contact_document_versions (department_id, status, created_at DESC);

CREATE TABLE IF NOT EXISTS app.field_contacts (
    id uuid PRIMARY KEY DEFAULT gen_random_uuid(),
    document_id uuid NOT NULL REFERENCES app.field_contact_documents(id) ON DELETE CASCADE,
    document_version_id uuid NOT NULL REFERENCES app.field_contact_document_versions(id) ON DELETE CASCADE,
    department_id uuid NOT NULL REFERENCES app.departments(id) ON DELETE CASCADE,
    sheet_name text NOT NULL DEFAULT 'Sheet1',
    row_number integer NOT NULL CHECK (row_number >= 1),
    full_name text NULL,
    email text NULL,
    email_valid boolean NOT NULL DEFAULT false,
    designation text NULL,
    field_team text NULL,
    responsibilities text NULL,
    jurisdiction_label text NULL,
    zone_or_ward text NULL,
    extra_attributes jsonb NOT NULL DEFAULT '{}'::jsonb,
    validation_issues jsonb NOT NULL DEFAULT '[]'::jsonb,
    is_active boolean NOT NULL DEFAULT false,
    created_at timestamptz NOT NULL DEFAULT now()
);

CREATE INDEX IF NOT EXISTS idx_field_contacts_dept_active_email
    ON app.field_contacts (department_id, is_active, lower(email))
    WHERE email IS NOT NULL;

CREATE INDEX IF NOT EXISTS idx_field_contacts_version
    ON app.field_contacts (document_version_id, sheet_name, row_number);

-- 2. Durable Human-in-the-Loop Field Work Tasks (Phase 2)
CREATE TABLE IF NOT EXISTS app.field_work_tasks (
    id uuid PRIMARY KEY DEFAULT gen_random_uuid(),
    grievance_id uuid NOT NULL REFERENCES app.grievances(id) ON DELETE CASCADE,
    department_id uuid NOT NULL REFERENCES app.departments(id) ON DELETE RESTRICT,
    jurisdiction_id uuid NULL REFERENCES app.jurisdictions(id) ON DELETE SET NULL,
    work_item_id uuid NULL REFERENCES app.department_ai_work_items(id) ON DELETE SET NULL,
    employee_run_id uuid NULL REFERENCES app.department_ai_runs(id) ON DELETE SET NULL,
    owner_user_id uuid NULL REFERENCES auth.users(id) ON DELETE SET NULL,
    owner_role text NOT NULL DEFAULT 'officer'
        CHECK (owner_role IN ('officer', 'supervisor', 'field_team', 'contractor')),
    workflow_state text NOT NULL DEFAULT 'WAITING_HUMAN_ACTION'
        CHECK (workflow_state IN (
            'WAITING_HUMAN_ACTION',
            'WAITING_APPROVAL',
            'WAITING_FIELD_RESPONSE',
            'READY_FOR_VERIFICATION',
            'COMPLETED',
            'BLOCKED',
            'CANCELLED'
        )),
    priority text NOT NULL DEFAULT 'MEDIUM'
        CHECK (priority IN ('LOW', 'MEDIUM', 'HIGH', 'CRITICAL')),
    action_required text NOT NULL CHECK (length(TRIM(BOTH FROM action_required)) >= 3),
    reason text NOT NULL DEFAULT '',
    required_evidence text NOT NULL DEFAULT '',
    dependencies_json jsonb NOT NULL DEFAULT '[]'::jsonb,
    due_at timestamptz NULL,
    reminder_next_at timestamptz NULL,
    reminders_sent integer NOT NULL DEFAULT 0 CHECK (reminders_sent >= 0),
    max_reminders integer NOT NULL DEFAULT 2 CHECK (max_reminders >= 0 AND max_reminders <= 5),
    contact_id uuid NULL REFERENCES app.field_contacts(id) ON DELETE SET NULL,
    contact_document_version_id uuid NULL REFERENCES app.field_contact_document_versions(id) ON DELETE SET NULL,
    contact_email_snapshot text NULL,
    contact_provenance_json jsonb NOT NULL DEFAULT '{}'::jsonb,
    needs_recipient_review boolean NOT NULL DEFAULT false,
    outbound_email_id uuid NULL,
    provider_thread_id text NULL,
    continuation_job_id uuid NULL REFERENCES app.workflow_jobs(id) ON DELETE SET NULL,
    completion_result text NULL,
    evidence_refs_json jsonb NOT NULL DEFAULT '[]'::jsonb,
    completed_by uuid NULL REFERENCES auth.users(id) ON DELETE SET NULL,
    completed_at timestamptz NULL,
    cancel_reason text NULL,
    idempotency_key text NULL UNIQUE,
    created_by uuid NULL REFERENCES auth.users(id) ON DELETE SET NULL,
    created_at timestamptz NOT NULL DEFAULT now(),
    updated_at timestamptz NOT NULL DEFAULT now()
);

CREATE INDEX IF NOT EXISTS idx_field_work_tasks_dept_state
    ON app.field_work_tasks (department_id, workflow_state, due_at NULLS LAST);

CREATE INDEX IF NOT EXISTS idx_field_work_tasks_grievance
    ON app.field_work_tasks (grievance_id, created_at DESC);

CREATE INDEX IF NOT EXISTS idx_field_work_tasks_reminders
    ON app.field_work_tasks (reminder_next_at)
    WHERE workflow_state = 'WAITING_FIELD_RESPONSE' AND reminder_next_at IS NOT NULL;

-- 3. Fieldwork Communications & Reply Correlation Receipts (Phases 4-5)
CREATE TABLE IF NOT EXISTS app.field_work_communications (
    id uuid PRIMARY KEY DEFAULT gen_random_uuid(),
    field_work_task_id uuid NULL REFERENCES app.field_work_tasks(id) ON DELETE CASCADE,
    grievance_id uuid NULL REFERENCES app.grievances(id) ON DELETE CASCADE,
    department_id uuid NOT NULL REFERENCES app.departments(id) ON DELETE CASCADE,
    direction text NOT NULL CHECK (direction IN ('outbound', 'inbound', 'quarantined')),
    delivery_status text NOT NULL DEFAULT 'DRAFT'
        CHECK (delivery_status IN (
            'DRAFT', 'PENDING_APPROVAL', 'SENDING', 'SENT', 'FAILED',
            'UNCERTAIN', 'MANUAL_COPY', 'RECEIVED', 'QUARANTINED'
        )),
    contact_document_version_id uuid NULL REFERENCES app.field_contact_document_versions(id) ON DELETE SET NULL,
    contact_sheet text NULL,
    contact_row_number integer NULL,
    recipient_email text NULL,
    sender_email text NULL,
    subject text NOT NULL DEFAULT '',
    body_text text NOT NULL DEFAULT '',
    rfc822_message_id text NULL,
    in_reply_to text NULL,
    references_header text NULL,
    provider_thread_id text NULL,
    provider_message_id text NULL,
    interpretation text NULL
        CHECK (interpretation IS NULL OR interpretation IN (
            'acknowledgment', 'work_in_progress', 'clarification_requested',
            'claimed_completion', 'missing_evidence', 'unsuccessful_repair',
            'auto_reply_ignored', 'spoofed_or_ambiguous'
        )),
    interpretation_summary text NULL,
    attachments_json jsonb NOT NULL DEFAULT '[]'::jsonb,
    quarantine_reason text NULL,
    idempotency_key text NOT NULL UNIQUE,
    created_by uuid NULL REFERENCES auth.users(id) ON DELETE SET NULL,
    sent_at timestamptz NULL,
    created_at timestamptz NOT NULL DEFAULT now(),
    updated_at timestamptz NOT NULL DEFAULT now()
);

CREATE INDEX IF NOT EXISTS idx_field_work_comms_task
    ON app.field_work_communications (field_work_task_id, created_at ASC);

CREATE INDEX IF NOT EXISTS idx_field_work_comms_thread
    ON app.field_work_communications (department_id, provider_thread_id)
    WHERE provider_thread_id IS NOT NULL;

CREATE INDEX IF NOT EXISTS idx_field_work_comms_rfc822
    ON app.field_work_communications (department_id, rfc822_message_id)
    WHERE rfc822_message_id IS NOT NULL;

-- 4. Atomic Version Activation RPC (Phase 3)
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

    SELECT * INTO v_ver
    FROM app.field_contact_document_versions
    WHERE id = p_version_id
    FOR UPDATE;
    IF NOT FOUND THEN
        RAISE EXCEPTION 'Contact document version not found.' USING ERRCODE = 'P0002';
    END IF;

    SELECT * INTO v_doc
    FROM app.field_contact_documents
    WHERE id = v_ver.document_id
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
    UPDATE app.field_contact_document_versions
    SET status = 'superseded'
    WHERE document_id = v_ver.document_id
      AND status = 'active'
      AND id <> p_version_id;
    GET DIAGNOSTICS v_superseded = ROW_COUNT;

    UPDATE app.field_contacts
    SET is_active = false
    WHERE document_id = v_ver.document_id
      AND is_active = true
      AND document_version_id <> p_version_id;

    UPDATE app.field_contact_document_versions
    SET status = 'active',
        approved_by = v_actor,
        approved_at = now()
    WHERE id = p_version_id;

    UPDATE app.field_contacts
    SET is_active = (email_valid = true)
    WHERE document_version_id = p_version_id;

    UPDATE app.field_contact_documents
    SET active_version_id = p_version_id,
        updated_at = now()
    WHERE id = v_ver.document_id;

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

-- 5. Enable RLS & Least-Privilege Grants
ALTER TABLE app.field_contact_documents ENABLE ROW LEVEL SECURITY;
ALTER TABLE app.field_contact_document_versions ENABLE ROW LEVEL SECURITY;
ALTER TABLE app.field_contacts ENABLE ROW LEVEL SECURITY;
ALTER TABLE app.field_work_tasks ENABLE ROW LEVEL SECURITY;
ALTER TABLE app.field_work_communications ENABLE ROW LEVEL SECURITY;

REVOKE ALL ON TABLE app.field_contact_documents FROM PUBLIC, anon;
REVOKE ALL ON TABLE app.field_contact_document_versions FROM PUBLIC, anon;
REVOKE ALL ON TABLE app.field_contacts FROM PUBLIC, anon;
REVOKE ALL ON TABLE app.field_work_tasks FROM PUBLIC, anon;
REVOKE ALL ON TABLE app.field_work_communications FROM PUBLIC, anon;

GRANT SELECT, INSERT, UPDATE ON TABLE app.field_contact_documents TO authenticated;
GRANT SELECT, INSERT, UPDATE ON TABLE app.field_contact_document_versions TO authenticated;
GRANT SELECT, INSERT, UPDATE ON TABLE app.field_contacts TO authenticated;
GRANT SELECT, INSERT, UPDATE ON TABLE app.field_work_tasks TO authenticated;
GRANT SELECT, INSERT, UPDATE ON TABLE app.field_work_communications TO authenticated;

GRANT SELECT, INSERT, UPDATE, DELETE ON TABLE app.field_contact_documents TO loksuno_service_worker;
GRANT SELECT, INSERT, UPDATE, DELETE ON TABLE app.field_contact_document_versions TO loksuno_service_worker;
GRANT SELECT, INSERT, UPDATE, DELETE ON TABLE app.field_contacts TO loksuno_service_worker;
GRANT SELECT, INSERT, UPDATE, DELETE ON TABLE app.field_work_tasks TO loksuno_service_worker;
GRANT SELECT, INSERT, UPDATE, DELETE ON TABLE app.field_work_communications TO loksuno_service_worker;

-- Helper predicates inside policies: platform admin OR active staff in the exact department
DROP POLICY IF EXISTS field_contact_docs_dept_access ON app.field_contact_documents;
CREATE POLICY field_contact_docs_dept_access ON app.field_contact_documents
    FOR ALL TO authenticated
    USING (
        app.is_platform_admin(app.current_actor_id())
        OR (
            EXISTS (
                SELECT 1 FROM app.staff_assignments sa
                WHERE sa.user_id = app.current_actor_id()
                  AND sa.is_active = true
                  AND (sa.expires_at IS NULL OR sa.expires_at > now())
                  AND sa.department_id = field_contact_documents.department_id
            )
            AND (scope_kind = 'department_shared' OR owner_user_id = app.current_actor_id())
        )
    )
    WITH CHECK (
        app.is_platform_admin(app.current_actor_id())
        OR EXISTS (
            SELECT 1 FROM app.staff_assignments sa
            WHERE sa.user_id = app.current_actor_id()
              AND sa.is_active = true
              AND (sa.expires_at IS NULL OR sa.expires_at > now())
              AND sa.department_id = field_contact_documents.department_id
        )
    );

DROP POLICY IF EXISTS field_contact_versions_dept_access ON app.field_contact_document_versions;
CREATE POLICY field_contact_versions_dept_access ON app.field_contact_document_versions
    FOR ALL TO authenticated
    USING (
        app.is_platform_admin(app.current_actor_id())
        OR EXISTS (
            SELECT 1 FROM app.staff_assignments sa
            WHERE sa.user_id = app.current_actor_id()
              AND sa.is_active = true
              AND (sa.expires_at IS NULL OR sa.expires_at > now())
              AND sa.department_id = field_contact_document_versions.department_id
        )
    )
    WITH CHECK (
        app.is_platform_admin(app.current_actor_id())
        OR EXISTS (
            SELECT 1 FROM app.staff_assignments sa
            WHERE sa.user_id = app.current_actor_id()
              AND sa.is_active = true
              AND (sa.expires_at IS NULL OR sa.expires_at > now())
              AND sa.department_id = field_contact_document_versions.department_id
        )
    );

DROP POLICY IF EXISTS field_contacts_dept_access ON app.field_contacts;
CREATE POLICY field_contacts_dept_access ON app.field_contacts
    FOR ALL TO authenticated
    USING (
        app.is_platform_admin(app.current_actor_id())
        OR EXISTS (
            SELECT 1 FROM app.staff_assignments sa
            WHERE sa.user_id = app.current_actor_id()
              AND sa.is_active = true
              AND (sa.expires_at IS NULL OR sa.expires_at > now())
              AND sa.department_id = field_contacts.department_id
        )
    )
    WITH CHECK (
        app.is_platform_admin(app.current_actor_id())
        OR EXISTS (
            SELECT 1 FROM app.staff_assignments sa
            WHERE sa.user_id = app.current_actor_id()
              AND sa.is_active = true
              AND (sa.expires_at IS NULL OR sa.expires_at > now())
              AND sa.department_id = field_contacts.department_id
        )
    );

DROP POLICY IF EXISTS field_work_tasks_dept_access ON app.field_work_tasks;
CREATE POLICY field_work_tasks_dept_access ON app.field_work_tasks
    FOR ALL TO authenticated
    USING (
        app.is_platform_admin(app.current_actor_id())
        OR EXISTS (
            SELECT 1 FROM app.staff_assignments sa
            WHERE sa.user_id = app.current_actor_id()
              AND sa.is_active = true
              AND (sa.expires_at IS NULL OR sa.expires_at > now())
              AND sa.department_id = field_work_tasks.department_id
        )
    )
    WITH CHECK (
        app.is_platform_admin(app.current_actor_id())
        OR EXISTS (
            SELECT 1 FROM app.staff_assignments sa
            WHERE sa.user_id = app.current_actor_id()
              AND sa.is_active = true
              AND (sa.expires_at IS NULL OR sa.expires_at > now())
              AND sa.department_id = field_work_tasks.department_id
        )
    );

DROP POLICY IF EXISTS field_work_comms_dept_access ON app.field_work_communications;
CREATE POLICY field_work_comms_dept_access ON app.field_work_communications
    FOR ALL TO authenticated
    USING (
        app.is_platform_admin(app.current_actor_id())
        OR EXISTS (
            SELECT 1 FROM app.staff_assignments sa
            WHERE sa.user_id = app.current_actor_id()
              AND sa.is_active = true
              AND (sa.expires_at IS NULL OR sa.expires_at > now())
              AND sa.department_id = field_work_communications.department_id
        )
    )
    WITH CHECK (
        app.is_platform_admin(app.current_actor_id())
        OR EXISTS (
            SELECT 1 FROM app.staff_assignments sa
            WHERE sa.user_id = app.current_actor_id()
              AND sa.is_active = true
              AND (sa.expires_at IS NULL OR sa.expires_at > now())
              AND sa.department_id = field_work_communications.department_id
        )
    );

DROP POLICY IF EXISTS backend_worker_scoped_access ON app.field_work_tasks;
CREATE POLICY backend_worker_scoped_access ON app.field_work_tasks
    FOR ALL TO loksuno_service_worker
    USING (current_setting('app.execution_context', true) = 'backend_worker')
    WITH CHECK (current_setting('app.execution_context', true) = 'backend_worker');

DROP POLICY IF EXISTS backend_worker_scoped_access ON app.field_work_communications;
CREATE POLICY backend_worker_scoped_access ON app.field_work_communications
    FOR ALL TO loksuno_service_worker
    USING (current_setting('app.execution_context', true) = 'backend_worker')
    WITH CHECK (current_setting('app.execution_context', true) = 'backend_worker');

DROP POLICY IF EXISTS backend_worker_scoped_access ON app.field_contacts;
CREATE POLICY backend_worker_scoped_access ON app.field_contacts
    FOR ALL TO loksuno_service_worker
    USING (current_setting('app.execution_context', true) = 'backend_worker')
    WITH CHECK (current_setting('app.execution_context', true) = 'backend_worker');
