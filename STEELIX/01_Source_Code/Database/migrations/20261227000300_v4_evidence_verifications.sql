-- Additive migration: Unified human evidence verification ledger for both
-- app.v4_proof_evidence (internal/citizen uploads) and correlated Gmail
-- app.department_email_intake_attachments.
--
-- Security & provenance invariants:
-- - Append-only revisioned records; unique partial index guarantees at most one
--   `is_current = true` verification per (case_id, source_kind, source_ref_id).
-- - Binds each decision to exact case_id, epoch, attempt_number, package/version,
--   cycle_id, source receipt, content SHA-256, rubric version, reviewer & role.
-- - Raw storage paths and credentials are never stored here or exposed to clients.
-- - authenticated role gets scoped SELECT only; writes happen strictly through
--   authorized backend service transactions (service_role / loksuno_service_worker).

BEGIN;

CREATE TABLE IF NOT EXISTS app.v4_evidence_verifications (
    verification_id TEXT PRIMARY KEY,
    case_id UUID NOT NULL REFERENCES app.grievances(id) ON DELETE RESTRICT,
    epoch INTEGER NOT NULL CHECK (epoch >= 1),
    attempt_number INTEGER NOT NULL CHECK (attempt_number >= 1),
    package_id TEXT NULL,
    package_version INTEGER NULL CHECK (package_version IS NULL OR package_version >= 1),
    cycle_id TEXT NULL,
    source_kind TEXT NOT NULL CHECK (
        source_kind IN ('v4_proof_evidence', 'inbound_email_attachment')
    ),
    source_ref_id TEXT NOT NULL,
    source_receipt_id TEXT NULL,
    content_sha256 TEXT NOT NULL,
    rubric_version TEXT NOT NULL,
    format_status TEXT NOT NULL CHECK (
        format_status IN (
            'none',
            'text_only',
            'validated_document',
            'validated_photo',
            'validated_photo_and_document',
            'rejected_or_failed'
        )
    ),
    relevance_status TEXT NOT NULL CHECK (
        relevance_status IN ('relevant', 'irrelevant', 'unverified', 'unknown')
    ),
    adequacy_status TEXT NOT NULL CHECK (
        adequacy_status IN ('adequate_for_rubric', 'insufficient', 'text_only_claim', 'none')
    ),
    decision TEXT NOT NULL CHECK (decision IN ('verified', 'rejected')),
    rationale TEXT NOT NULL CHECK (char_length(btrim(rationale)) >= 5),
    reviewer_user_id UUID NOT NULL,
    reviewer_role TEXT NOT NULL CHECK (reviewer_role IN ('officer', 'supervisor', 'admin')),
    expected_case_version INTEGER NOT NULL DEFAULT 1,
    review_revision INTEGER NOT NULL DEFAULT 1 CHECK (review_revision >= 1),
    is_current BOOLEAN NOT NULL DEFAULT true,
    invalidated_reason TEXT NULL,
    invalidated_at TIMESTAMPTZ NULL,
    created_at TIMESTAMPTZ NOT NULL DEFAULT now()
);

CREATE UNIQUE INDEX IF NOT EXISTS uq_v4_evidence_verif_current
    ON app.v4_evidence_verifications (case_id, source_kind, source_ref_id)
    WHERE is_current = true;

CREATE INDEX IF NOT EXISTS idx_v4_evidence_verif_case_epoch
    ON app.v4_evidence_verifications (case_id, epoch, is_current, decision);

ALTER TABLE app.v4_evidence_verifications ENABLE ROW LEVEL SECURITY;
ALTER TABLE app.v4_evidence_verifications FORCE ROW LEVEL SECURITY;

REVOKE ALL ON TABLE app.v4_evidence_verifications FROM PUBLIC, anon;
REVOKE SELECT ON TABLE app.v4_evidence_verifications FROM authenticated;

GRANT SELECT (
    verification_id, case_id, epoch, attempt_number, package_id, package_version,
    cycle_id, source_kind, source_ref_id, source_receipt_id, content_sha256,
    rubric_version, format_status, relevance_status, adequacy_status,
    decision, rationale, reviewer_role, review_revision, is_current,
    invalidated_reason, invalidated_at, created_at
) ON TABLE app.v4_evidence_verifications TO authenticated;
GRANT ALL ON TABLE app.v4_evidence_verifications TO service_role;

DO $$
BEGIN
    IF EXISTS (SELECT 1 FROM pg_roles WHERE rolname = 'loksuno_service_worker') THEN
        EXECUTE 'GRANT SELECT, INSERT, UPDATE, DELETE ON TABLE app.v4_evidence_verifications TO loksuno_service_worker';
        EXECUTE 'DROP POLICY IF EXISTS v4_evidence_verif_worker_all ON app.v4_evidence_verifications';
        EXECUTE 'CREATE POLICY v4_evidence_verif_worker_all ON app.v4_evidence_verifications FOR ALL TO loksuno_service_worker USING (true) WITH CHECK (true)';
    END IF;
END
$$;

DROP POLICY IF EXISTS v4_evidence_verif_service_all ON app.v4_evidence_verifications;
CREATE POLICY v4_evidence_verif_service_all ON app.v4_evidence_verifications
    FOR ALL TO service_role USING (true) WITH CHECK (true);

DROP POLICY IF EXISTS v4_evidence_verif_scoped_select ON app.v4_evidence_verifications;
CREATE POLICY v4_evidence_verif_scoped_select ON app.v4_evidence_verifications
    FOR SELECT TO authenticated
    USING (
        EXISTS (
            SELECT 1 FROM app.grievances g
            WHERE g.id = case_id
              AND (
                  (is_current = true AND g.citizen_user_id = app.current_actor_id())
                  OR EXISTS (
                      SELECT 1 FROM app.staff_assignments sa
                      WHERE sa.user_id = app.current_actor_id()
                        AND sa.is_active = true
                        AND (sa.expires_at IS NULL OR sa.expires_at > now())
                        AND (
                            sa.role = 'admin'
                            OR (
                                sa.role = 'supervisor'
                                AND sa.department_id = g.department_id
                            )
                            OR (
                                sa.role = 'officer'
                                AND sa.department_id = g.department_id
                                AND (sa.jurisdiction_id IS NULL OR sa.jurisdiction_id = g.jurisdiction_id)
                            )
                        )
                  )
              )
        )
    );

COMMIT;
