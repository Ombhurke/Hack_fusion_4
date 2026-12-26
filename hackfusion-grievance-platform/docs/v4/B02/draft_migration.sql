-- DRAFT SQL (B02 — Private Proof Intake & Sanitized Derivatives)
-- For Developer A review, migration numbering, and publication under supabase/migrations/.
-- Developer B MUST NOT apply this directly to shared/hosted databases.
-- Dependencies: app.grievances(id), app.staff_assignments(user_id, role, is_active, expires_at).

BEGIN;

CREATE TABLE IF NOT EXISTS app.v4_proof_packages (
    package_id TEXT PRIMARY KEY,
    version INTEGER NOT NULL CHECK (version >= 1),
    case_id UUID NOT NULL REFERENCES app.grievances(id) ON DELETE RESTRICT,
    incident_id TEXT NULL,
    task_id TEXT NULL,
    attempt_number INTEGER NOT NULL CHECK (attempt_number >= 1),
    cycle_id TEXT NULL,
    approved_shared_repair BOOLEAN NOT NULL DEFAULT false,
    requires_photo BOOLEAN NOT NULL DEFAULT true,
    no_photo_intake_note TEXT NULL,
    consultation_due_at TIMESTAMPTZ NULL,
    legal_hold BOOLEAN NOT NULL DEFAULT false,
    created_at TIMESTAMPTZ NOT NULL DEFAULT now()
);

CREATE INDEX IF NOT EXISTS idx_v4_proof_packages_case
    ON app.v4_proof_packages (case_id, version DESC, created_at DESC);

CREATE TABLE IF NOT EXISTS app.v4_proof_evidence (
    evidence_id TEXT PRIMARY KEY,
    package_id TEXT NOT NULL REFERENCES app.v4_proof_packages(package_id) ON DELETE RESTRICT,
    package_version INTEGER NOT NULL CHECK (package_version >= 1),
    case_id UUID NOT NULL REFERENCES app.grievances(id) ON DELETE RESTRICT,
    incident_id TEXT NULL,
    task_id TEXT NULL,
    attempt_number INTEGER NOT NULL CHECK (attempt_number >= 1),
    cycle_id TEXT NULL,
    actor_id UUID NOT NULL,
    source_role TEXT NOT NULL CHECK (
        source_role IN (
            'citizen_owner',
            'officer',
            'contractor_email',
            'supervisor',
            'field_inspector'
        )
    ),
    original_filename TEXT NOT NULL,
    verified_mime_type TEXT NOT NULL,
    file_size_bytes BIGINT NOT NULL CHECK (file_size_bytes >= 0),
    original_content_sha256 TEXT NOT NULL,
    sanitized_content_sha256 TEXT NULL,
    storage_key TEXT NOT NULL UNIQUE,
    upload_state TEXT NOT NULL CHECK (upload_state IN ('STAGED', 'FINALIZED', 'QUARANTINED')),
    quarantine_reason TEXT NULL,
    received_at TIMESTAMPTZ NOT NULL DEFAULT now(),
    claimed_capture_at TIMESTAMPTZ NULL,
    location_source TEXT NOT NULL DEFAULT 'unknown'
        CHECK (location_source IN ('manual', 'live_gps', 'asset_record', 'unknown')),
    location_accuracy_m DOUBLE PRECISION NULL CHECK (location_accuracy_m IS NULL OR location_accuracy_m >= 0),
    image_width INTEGER NULL CHECK (image_width IS NULL OR image_width >= 1),
    image_height INTEGER NULL CHECK (image_height IS NULL OR image_height >= 1),
    exif_stripped BOOLEAN NOT NULL DEFAULT false,
    metadata_sanitized BOOLEAN NOT NULL DEFAULT false,
    flagged_reuse BOOLEAN NOT NULL DEFAULT false,
    reuse_reason TEXT NULL,
    legal_hold BOOLEAN NOT NULL DEFAULT false,
    scoped_idempotency_key TEXT NULL UNIQUE,
    payload_fingerprint TEXT NULL
);

CREATE TABLE IF NOT EXISTS app.v4_proof_derivatives (
    derivative_id TEXT PRIMARY KEY,
    evidence_id TEXT NOT NULL REFERENCES app.v4_proof_evidence(evidence_id) ON DELETE RESTRICT,
    case_id UUID NOT NULL REFERENCES app.grievances(id) ON DELETE RESTRICT,
    role_scope TEXT NOT NULL CHECK (role_scope IN ('citizen_owner', 'officer', 'supervisor', 'public_safe')),
    storage_key TEXT NOT NULL UNIQUE,
    verified_mime_type TEXT NOT NULL,
    content_sha256 TEXT NOT NULL,
    file_size_bytes BIGINT NOT NULL CHECK (file_size_bytes >= 0),
    metadata_stripped BOOLEAN NOT NULL DEFAULT true,
    contains_exif BOOLEAN NOT NULL DEFAULT false,
    contains_precise_gps BOOLEAN NOT NULL DEFAULT false,
    contains_personal_contacts BOOLEAN NOT NULL DEFAULT false,
    contains_internal_storage_key BOOLEAN NOT NULL DEFAULT false,
    captured_or_received_at TIMESTAMPTZ NOT NULL,
    UNIQUE (evidence_id, role_scope)
);

CREATE INDEX IF NOT EXISTS idx_v4_proof_evidence_package
    ON app.v4_proof_evidence (package_id, received_at ASC);

CREATE INDEX IF NOT EXISTS idx_v4_proof_evidence_orig_sha256
    ON app.v4_proof_evidence (original_content_sha256)
    WHERE upload_state = 'FINALIZED';

CREATE INDEX IF NOT EXISTS idx_v4_proof_evidence_san_sha256
    ON app.v4_proof_evidence (sanitized_content_sha256)
    WHERE upload_state = 'FINALIZED';

CREATE INDEX IF NOT EXISTS idx_v4_proof_derivatives_evidence
    ON app.v4_proof_derivatives (evidence_id);

ALTER TABLE app.v4_proof_packages ENABLE ROW LEVEL SECURITY;
ALTER TABLE app.v4_proof_packages FORCE ROW LEVEL SECURITY;
ALTER TABLE app.v4_proof_evidence ENABLE ROW LEVEL SECURITY;
ALTER TABLE app.v4_proof_evidence FORCE ROW LEVEL SECURITY;
ALTER TABLE app.v4_proof_derivatives ENABLE ROW LEVEL SECURITY;
ALTER TABLE app.v4_proof_derivatives FORCE ROW LEVEL SECURITY;

REVOKE ALL ON TABLE app.v4_proof_packages FROM PUBLIC, anon;
REVOKE ALL ON TABLE app.v4_proof_evidence FROM PUBLIC, anon;
REVOKE ALL ON TABLE app.v4_proof_derivatives FROM PUBLIC, anon;

GRANT SELECT ON TABLE app.v4_proof_packages TO authenticated;
GRANT ALL ON TABLE app.v4_proof_packages TO service_role;
GRANT SELECT ON TABLE app.v4_proof_evidence TO authenticated;
GRANT ALL ON TABLE app.v4_proof_evidence TO service_role;
GRANT SELECT ON TABLE app.v4_proof_derivatives TO authenticated;
GRANT ALL ON TABLE app.v4_proof_derivatives TO service_role;

-- Service role policies (backend repositories run under service_role with caller-scoped auth checks).
DROP POLICY IF EXISTS v4_proof_packages_service_all ON app.v4_proof_packages;
CREATE POLICY v4_proof_packages_service_all ON app.v4_proof_packages
    FOR ALL TO service_role USING (true) WITH CHECK (true);

DROP POLICY IF EXISTS v4_proof_evidence_service_all ON app.v4_proof_evidence;
CREATE POLICY v4_proof_evidence_service_all ON app.v4_proof_evidence
    FOR ALL TO service_role USING (true) WITH CHECK (true);

DROP POLICY IF EXISTS v4_proof_derivatives_service_all ON app.v4_proof_derivatives;
CREATE POLICY v4_proof_derivatives_service_all ON app.v4_proof_derivatives
    FOR ALL TO service_role USING (true) WITH CHECK (true);

-- Authenticated SELECT policies (writes go exclusively through authorized backend endpoints).
DROP POLICY IF EXISTS v4_proof_packages_scoped_select ON app.v4_proof_packages;
CREATE POLICY v4_proof_packages_scoped_select ON app.v4_proof_packages
    FOR SELECT TO authenticated
    USING (
        EXISTS (
            SELECT 1 FROM app.grievances g
            WHERE g.id = case_id
              AND (
                  g.citizen_user_id = auth.uid()
                  OR EXISTS (
                      SELECT 1 FROM app.staff_assignments sa
                      WHERE sa.user_id = auth.uid()
                        AND sa.is_active = true
                        AND (sa.expires_at IS NULL OR sa.expires_at > now())
                        AND (
                            sa.role = 'admin'
                            OR (sa.role IN ('officer', 'supervisor') AND sa.department_id = g.department_id)
                        )
                  )
              )
        )
    );

DROP POLICY IF EXISTS v4_proof_evidence_scoped_select ON app.v4_proof_evidence;
CREATE POLICY v4_proof_evidence_scoped_select ON app.v4_proof_evidence
    FOR SELECT TO authenticated
    USING (
        EXISTS (
            SELECT 1 FROM app.grievances g
            WHERE g.id = case_id
              AND (
                  (upload_state = 'FINALIZED' AND g.citizen_user_id = auth.uid())
                  OR EXISTS (
                      SELECT 1 FROM app.staff_assignments sa
                      WHERE sa.user_id = auth.uid()
                        AND sa.is_active = true
                        AND (sa.expires_at IS NULL OR sa.expires_at > now())
                        AND (
                            sa.role = 'admin'
                            OR (sa.role IN ('officer', 'supervisor') AND sa.department_id = g.department_id)
                        )
                  )
              )
        )
    );

DROP POLICY IF EXISTS v4_proof_derivatives_scoped_select ON app.v4_proof_derivatives;
CREATE POLICY v4_proof_derivatives_scoped_select ON app.v4_proof_derivatives
    FOR SELECT TO authenticated
    USING (
        (role_scope IN ('officer', 'supervisor') AND EXISTS (
            SELECT 1 FROM app.grievances g
            JOIN app.staff_assignments sa ON sa.department_id = g.department_id OR sa.role = 'admin'
            WHERE g.id = case_id
              AND sa.user_id = auth.uid()
              AND sa.is_active = true
              AND (sa.expires_at IS NULL OR sa.expires_at > now())
              AND sa.role IN ('officer', 'supervisor', 'admin')
        ))
        OR (role_scope = 'citizen_owner' AND EXISTS (
            SELECT 1 FROM app.grievances g
            WHERE g.id = case_id AND g.citizen_user_id = auth.uid()
        ))
    );

COMMIT;

-- ROLLBACK NOTES:
-- Verify no rows have legal_hold = true before dropping tables in non-production environments.
--   SELECT count(*) FROM app.v4_proof_evidence WHERE legal_hold = true;
-- Reverse DDL (child -> parent):
--   DROP TABLE IF EXISTS app.v4_proof_derivatives;
--   DROP TABLE IF EXISTS app.v4_proof_evidence;
--   DROP TABLE IF EXISTS app.v4_proof_packages;
-- Always archive private storage objects separately; never purge objects referenced by legal_hold.
