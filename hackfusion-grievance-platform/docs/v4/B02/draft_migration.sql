-- DRAFT SQL (B02 — Private Proof Intake & Sanitized Derivatives)
-- For Developer A review, migration numbering, and publication under supabase/migrations/.
-- Developer B MUST NOT apply this directly to shared/hosted databases.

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
    source_role TEXT NOT NULL,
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
    location_source TEXT NOT NULL DEFAULT 'unknown',
    location_accuracy_m DOUBLE PRECISION NULL,
    image_width INTEGER NULL,
    image_height INTEGER NULL,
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

CREATE INDEX IF NOT EXISTS idx_v4_proof_evidence_orig_sha256
    ON app.v4_proof_evidence (original_content_sha256)
    WHERE upload_state = 'FINALIZED';

CREATE INDEX IF NOT EXISTS idx_v4_proof_evidence_san_sha256
    ON app.v4_proof_evidence (sanitized_content_sha256)
    WHERE upload_state = 'FINALIZED';

ALTER TABLE app.v4_proof_packages ENABLE ROW LEVEL SECURITY;
ALTER TABLE app.v4_proof_packages FORCE ROW LEVEL SECURITY;
ALTER TABLE app.v4_proof_evidence ENABLE ROW LEVEL SECURITY;
ALTER TABLE app.v4_proof_evidence FORCE ROW LEVEL SECURITY;
ALTER TABLE app.v4_proof_derivatives ENABLE ROW LEVEL SECURITY;
ALTER TABLE app.v4_proof_derivatives FORCE ROW LEVEL SECURITY;
