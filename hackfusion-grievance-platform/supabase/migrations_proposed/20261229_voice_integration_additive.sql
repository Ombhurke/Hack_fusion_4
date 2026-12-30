-- PROPOSED ADDITIVE MIGRATION ONLY — DO NOT APPLY TO HOSTED SUPABASE WITHOUT APPROVAL.
-- Validated against real schema:
--   * app.grievances.id (UUID PRIMARY KEY — NOT grievance_id)
--   * app.departments.id (UUID PRIMARY KEY) / app.departments.source_department_id (TEXT)
--   * app.staff_assignments (user_id, department_id, role, is_active)
--   * app.platform_admins (user_id, is_active)
-- All tables are strictly additive; zero changes to existing tables, workflows, or data.

CREATE TABLE IF NOT EXISTS app.voice_call_suggestions (
    suggestion_id TEXT PRIMARY KEY,
    grievance_id UUID NULL REFERENCES app.grievances(id) ON DELETE RESTRICT,
    case_ref TEXT NOT NULL,
    case_version INTEGER NOT NULL CHECK (case_version >= 1),
    department_id TEXT,
    objective_type TEXT NOT NULL CHECK (objective_type IN ('clarification', 'resolution_verification')),
    cycle_id TEXT,
    reason_code TEXT NOT NULL,
    reason_summary TEXT NOT NULL,
    questions_json JSONB NOT NULL DEFAULT '[]'::jsonb,
    missing_fields_json JSONB NOT NULL DEFAULT '[]'::jsonb,
    authorized_contact_hint TEXT,
    deadline_at TIMESTAMPTZ,
    source_event_kind TEXT NOT NULL DEFAULT 'ai_employee',
    schedule_state TEXT NOT NULL DEFAULT 'pending_officer_review',
    sensitive_or_identity_hiding BOOLEAN NOT NULL DEFAULT FALSE,
    status TEXT NOT NULL,
    decision_note TEXT,
    decided_by_user_id UUID NULL REFERENCES app.user_profiles(id),
    created_at TIMESTAMPTZ NOT NULL DEFAULT NOW(),
    updated_at TIMESTAMPTZ NOT NULL DEFAULT NOW()
);

CREATE UNIQUE INDEX IF NOT EXISTS idx_voice_call_suggestions_idemp
    ON app.voice_call_suggestions (case_ref, case_version, objective_type, COALESCE(cycle_id, ''), reason_code);

CREATE INDEX IF NOT EXISTS idx_voice_call_suggestions_dept_status
    ON app.voice_call_suggestions (department_id, status, created_at DESC);

CREATE TABLE IF NOT EXISTS app.voice_pending_drafts (
    draft_id TEXT PRIMARY KEY,
    owner_user_id UUID NOT NULL REFERENCES app.user_profiles(id),
    conversation_id TEXT NOT NULL,
    category_id TEXT NOT NULL REFERENCES app.category_master(category_id),
    subcategory TEXT NOT NULL DEFAULT 'General',
    department_id TEXT,
    title TEXT NOT NULL,
    description TEXT NOT NULL,
    taluka TEXT NOT NULL,
    jurisdiction_id UUID NULL REFERENCES app.jurisdictions(id),
    locality TEXT NOT NULL,
    desired_outcome TEXT,
    language TEXT NOT NULL DEFAULT 'en' CHECK (language IN ('en', 'hi', 'mr')),
    explicitly_confirmed BOOLEAN NOT NULL DEFAULT FALSE,
    status TEXT NOT NULL CHECK (status IN ('pending_citizen_review', 'submitted', 'discarded')),
    case_ref TEXT,
    idempotency_key TEXT NOT NULL UNIQUE,
    created_at TIMESTAMPTZ NOT NULL DEFAULT NOW(),
    updated_at TIMESTAMPTZ NOT NULL DEFAULT NOW()
);

CREATE TABLE IF NOT EXISTS app.voice_scoped_sessions (
    session_id TEXT PRIMARY KEY,
    cap_hash TEXT NOT NULL UNIQUE,
    actor_user_id UUID NULL REFERENCES app.user_profiles(id),
    actor_role TEXT NOT NULL CHECK (actor_role IN ('citizen', 'officer', 'admin', 'inbound_pstn')),
    transport TEXT NOT NULL CHECK (transport IN ('browser_voice', 'pstn_phone')),
    department_id TEXT,
    objective_type TEXT NOT NULL,
    case_ref TEXT,
    case_version INTEGER,
    cycle_id TEXT,
    conversation_id TEXT UNIQUE,
    language TEXT NOT NULL DEFAULT 'en' CHECK (language IN ('en', 'hi', 'mr')),
    consent_confirmed BOOLEAN NOT NULL DEFAULT FALSE,
    identity_verified BOOLEAN NOT NULL DEFAULT FALSE,
    expires_at TIMESTAMPTZ NOT NULL,
    consumed BOOLEAN NOT NULL DEFAULT FALSE,
    revoked BOOLEAN NOT NULL DEFAULT FALSE,
    ended_at TIMESTAMPTZ,
    created_at TIMESTAMPTZ NOT NULL DEFAULT NOW()
);

CREATE TABLE IF NOT EXISTS app.voice_case_submissions (
    id BIGSERIAL PRIMARY KEY,
    submission_id TEXT NOT NULL,
    conversation_id TEXT NOT NULL,
    grievance_id UUID NULL REFERENCES app.grievances(id) ON DELETE RESTRICT,
    case_ref TEXT NOT NULL,
    case_version INTEGER NOT NULL CHECK (case_version >= 1),
    cycle_id TEXT,
    kind TEXT NOT NULL CHECK (kind IN ('clarification', 'resolution_verification')),
    source_transport TEXT NOT NULL CHECK (source_transport IN ('pstn_phone', 'browser_voice')),
    explicitly_confirmed BOOLEAN NOT NULL DEFAULT FALSE,
    payload_json JSONB NOT NULL,
    review_status TEXT NOT NULL,
    ai_employee_next_action TEXT,
    disagreement_detected BOOLEAN NOT NULL DEFAULT FALSE,
    is_late BOOLEAN NOT NULL DEFAULT FALSE,
    recorded_at TIMESTAMPTZ NOT NULL,
    UNIQUE (case_ref, conversation_id, kind, submission_id)
);

CREATE TABLE IF NOT EXISTS app.voice_channel_provenance (
    id BIGSERIAL PRIMARY KEY,
    case_ref TEXT NOT NULL,
    channel TEXT NOT NULL CHECK (channel IN ('email', 'whatsapp', 'voice')),
    transport TEXT,
    conversation_id TEXT,
    outcome TEXT NOT NULL,
    explicitly_confirmed BOOLEAN NOT NULL DEFAULT FALSE,
    is_late BOOLEAN NOT NULL DEFAULT FALSE,
    recorded_at TIMESTAMPTZ NOT NULL DEFAULT NOW()
);

CREATE INDEX IF NOT EXISTS idx_voice_channel_provenance_case
    ON app.voice_channel_provenance (case_ref, recorded_at ASC);

CREATE TABLE IF NOT EXISTS app.voice_provider_callbacks (
    dedup_key TEXT PRIMARY KEY,
    conversation_id TEXT NOT NULL,
    session_id TEXT NULL REFERENCES app.voice_scoped_sessions(session_id),
    case_ref TEXT,
    kind TEXT NOT NULL,
    call_outcome TEXT,
    summary_redacted TEXT,
    received_at TIMESTAMPTZ NOT NULL DEFAULT NOW()
);

CREATE TABLE IF NOT EXISTS app.voice_audit_events (
    event_id TEXT PRIMARY KEY,
    case_ref TEXT,
    department_id TEXT,
    kind TEXT NOT NULL,
    outcome TEXT NOT NULL,
    detail TEXT,
    created_at TIMESTAMPTZ NOT NULL DEFAULT NOW()
);

CREATE INDEX IF NOT EXISTS idx_voice_audit_events_dept_time
    ON app.voice_audit_events (department_id, created_at DESC);

CREATE TABLE IF NOT EXISTS app.voice_unified_reservations (
    reservation_id TEXT PRIMARY KEY,
    actor_hash TEXT NOT NULL,
    case_ref TEXT,
    transport TEXT NOT NULL CHECK (transport IN ('browser_voice', 'pstn_phone')),
    status TEXT NOT NULL CHECK (status IN ('active', 'released', 'completed', 'failed', 'unknown')),
    created_at TIMESTAMPTZ NOT NULL DEFAULT NOW(),
    released_at TIMESTAMPTZ
);

CREATE INDEX IF NOT EXISTS idx_voice_reservations_active
    ON app.voice_unified_reservations (status, created_at DESC);

-- Strict RLS: deny direct anon/citizen cross-row access; backend service role mediates mutations.
ALTER TABLE app.voice_call_suggestions ENABLE ROW LEVEL SECURITY;
ALTER TABLE app.voice_pending_drafts ENABLE ROW LEVEL SECURITY;
ALTER TABLE app.voice_scoped_sessions ENABLE ROW LEVEL SECURITY;
ALTER TABLE app.voice_case_submissions ENABLE ROW LEVEL SECURITY;
ALTER TABLE app.voice_channel_provenance ENABLE ROW LEVEL SECURITY;
ALTER TABLE app.voice_provider_callbacks ENABLE ROW LEVEL SECURITY;
ALTER TABLE app.voice_audit_events ENABLE ROW LEVEL SECURITY;
ALTER TABLE app.voice_unified_reservations ENABLE ROW LEVEL SECURITY;

-- Citizens may ONLY read their own pending voice drafts; never mutate officer/admin voice records.
DROP POLICY IF EXISTS voice_pending_drafts_owner_select ON app.voice_pending_drafts;
CREATE POLICY voice_pending_drafts_owner_select
    ON app.voice_pending_drafts FOR SELECT TO authenticated
    USING (owner_user_id = auth.uid());

-- Active officers/supervisors may ONLY read suggestions & submissions in their assigned department.
DROP POLICY IF EXISTS voice_suggestions_dept_select ON app.voice_call_suggestions;
CREATE POLICY voice_suggestions_dept_select
    ON app.voice_call_suggestions FOR SELECT TO authenticated
    USING (
        EXISTS (
            SELECT 1 FROM app.staff_assignments sa
            JOIN app.departments d ON d.id = sa.department_id
            WHERE sa.user_id = auth.uid()
              AND sa.is_active = true
              AND sa.role IN ('officer', 'supervisor')
              AND (d.id::text = department_id OR d.source_department_id = department_id)
        )
        OR EXISTS (
            SELECT 1 FROM app.platform_admins pa
            WHERE pa.user_id = auth.uid() AND pa.is_active = true
        )
    );

DROP POLICY IF EXISTS voice_submissions_dept_select ON app.voice_case_submissions;
CREATE POLICY voice_submissions_dept_select
    ON app.voice_case_submissions FOR SELECT TO authenticated
    USING (
        EXISTS (
            SELECT 1 FROM app.grievances g
            JOIN app.staff_assignments sa ON sa.department_id = g.department_id
            WHERE g.tracking_ref = case_ref
              AND sa.user_id = auth.uid()
              AND sa.is_active = true
              AND sa.role IN ('officer', 'supervisor')
        )
        OR EXISTS (
            SELECT 1 FROM app.platform_admins pa
            WHERE pa.user_id = auth.uid() AND pa.is_active = true
        )
    );

DROP POLICY IF EXISTS voice_audit_admin_select ON app.voice_audit_events;
CREATE POLICY voice_audit_admin_select
    ON app.voice_audit_events FOR SELECT TO authenticated
    USING (
        EXISTS (
            SELECT 1 FROM app.platform_admins pa
            WHERE pa.user_id = auth.uid() AND pa.is_active = true
        )
    );
