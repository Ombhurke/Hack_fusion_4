-- DRAFT SQL (B02 — Private Proof Intake)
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
    case_id UUID NOT NULL REFERENCES app.grievances(id) ON DELETE RESTRICT,
    incident_id TEXT NULL,
    task_id TEXT NULL,
    attempt_number INTEGER NOT NULL CHECK (attempt_number >= 1),
    cycle_id TEXT NULL,
    source_role TEXT NOT NULL,
    original_filename TEXT NOT NULL,
    verified_mime_type TEXT NOT NULL,
    file_size_bytes BIGINT NOT NULL CHECK (file_size_bytes >= 0),
    content_sha256 TEXT NOT NULL,
    storage_key TEXT NOT NULL UNIQUE,
    upload_state TEXT NOT NULL CHECK (upload_state IN ('STAGED', 'FINALIZED', 'QUARANTINED')),
    quarantine_reason TEXT NULL,
    received_at TIMESTAMPTZ NOT NULL DEFAULT now(),
    claimed_capture_at TIMESTAMPTZ NULL,
    location_source TEXT NOT NULL DEFAULT 'unknown',
    location_accuracy_m DOUBLE PRECISION NULL,
    exif_stripped BOOLEAN NOT NULL DEFAULT false,
    metadata_sanitized BOOLEAN NOT NULL DEFAULT false,
    flagged_reuse BOOLEAN NOT NULL DEFAULT false,
    reuse_reason TEXT NULL,
    legal_hold BOOLEAN NOT NULL DEFAULT false,
    idempotency_key TEXT NULL UNIQUE
);

CREATE INDEX IF NOT EXISTS idx_v4_proof_evidence_sha256
    ON app.v4_proof_evidence (content_sha256)
    WHERE upload_state = 'FINALIZED';

ALTER TABLE app.v4_proof_packages ENABLE ROW LEVEL SECURITY;
ALTER TABLE app.v4_proof_packages FORCE ROW LEVEL SECURITY;
ALTER TABLE app.v4_proof_evidence ENABLE ROW LEVEL SECURITY;
ALTER TABLE app.v4_proof_evidence FORCE ROW LEVEL SECURITY;

-- RLS test contract for A:
-- 1. Citizen owner can SELECT finalized rows for their own case_id ONLY; never QUARANTINED or STAGED.
-- 2. Active unexpired same-department staff can SELECT/INSERT for in-scope grievances.
-- 3. Cross-department staff and unrelated citizens receive 0 rows on SELECT and 42501 on INSERT.
-- 4. No UPDATE/DELETE on FINALIZED rows or legal_hold = true rows.
