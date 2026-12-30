-- =============================================================================
-- LokSuno Nyaya — Module 2: Coordination Unit, Officer Assignment & Referral Partner Directory
-- Additive, backward-compatible migration. Zero destructive operations.
-- Preserves all 28 municipal departments (does NOT add a 29th department).
--
-- ROLLBACK (run manually only if reverting Module 2):
--   DROP TABLE IF EXISTS app.nyaya_partner_audit_logs;
--   DROP TABLE IF EXISTS app.nyaya_referral_partners;
--   DROP TABLE IF EXISTS app.nyaya_private_case_notes;
--   DROP TABLE IF EXISTS app.nyaya_case_assignments;
--   DROP TABLE IF EXISTS app.nyaya_case_conflicts;
--   DROP TABLE IF EXISTS app.nyaya_officer_profiles;
-- =============================================================================

-- 1. Scoped Sensitive-Case Officer Profiles (NO 29th department created)
-- Administrators may configure officers here without automatically gaining
-- read access to confidential complaint content.
CREATE TABLE IF NOT EXISTS app.nyaya_officer_profiles (
  id UUID PRIMARY KEY,
  officer_user_id UUID NOT NULL UNIQUE,
  display_name TEXT NOT NULL,
  is_active BOOLEAN NOT NULL DEFAULT true,
  can_handle_sensitive_cases BOOLEAN NOT NULL DEFAULT false,
  can_manage_directory BOOLEAN NOT NULL DEFAULT false,
  jurisdiction_scope TEXT NOT NULL DEFAULT 'NANDED_DISTRICT',
  covered_talukas JSONB NOT NULL DEFAULT '[]'::jsonb,
  specializations JSONB NOT NULL DEFAULT '[]'::jsonb,
  availability_status TEXT NOT NULL DEFAULT 'AVAILABLE' CHECK (
    availability_status IN ('AVAILABLE', 'LIMITED', 'UNAVAILABLE')
  ),
  max_concurrent_cases INTEGER NOT NULL DEFAULT 5 CHECK (max_concurrent_cases >= 0),
  active_workload INTEGER NOT NULL DEFAULT 0 CHECK (active_workload >= 0),
  configured_by_admin_id UUID NULL,
  created_at TIMESTAMPTZ NOT NULL DEFAULT NOW(),
  updated_at TIMESTAMPTZ NOT NULL DEFAULT NOW()
);

CREATE INDEX IF NOT EXISTS idx_nyaya_officers_eligible
  ON app.nyaya_officer_profiles (is_active, can_handle_sensitive_cases, availability_status);

-- 2. Conflict-of-Interest Registry (mandatory check BEFORE workload ranking)
CREATE TABLE IF NOT EXISTS app.nyaya_case_conflicts (
  id UUID PRIMARY KEY,
  protected_case_id UUID NOT NULL REFERENCES app.nyaya_protected_cases(id) ON DELETE RESTRICT,
  officer_user_id UUID NOT NULL,
  conflict_type TEXT NOT NULL CHECK (conflict_type IN (
    'NAMED_IN_COMPLAINT',
    'SELF_DECLARED',
    'PRIOR_PERSONAL_CONNECTION',
    'DEPARTMENT_CONFLICT',
    'OTHER_CONFLICT'
  )),
  reason_redacted TEXT NOT NULL DEFAULT '',
  declared_by_user_id UUID NOT NULL,
  is_active BOOLEAN NOT NULL DEFAULT true,
  created_at TIMESTAMPTZ NOT NULL DEFAULT NOW(),
  UNIQUE (protected_case_id, officer_user_id, conflict_type)
);

CREATE INDEX IF NOT EXISTS idx_nyaya_conflicts_case
  ON app.nyaya_case_conflicts (protected_case_id, officer_user_id)
  WHERE is_active = true;

-- 3. Auditable Assignment & Reassignment History (transactional ownership + idempotency)
CREATE TABLE IF NOT EXISTS app.nyaya_case_assignments (
  id UUID PRIMARY KEY,
  protected_case_id UUID NOT NULL REFERENCES app.nyaya_protected_cases(id) ON DELETE RESTRICT,
  officer_user_id UUID NOT NULL,
  previous_officer_user_id UUID NULL,
  assignment_kind TEXT NOT NULL CHECK (assignment_kind IN (
    'AUTO_ASSIGN',
    'MANUAL_ASSIGN',
    'REASSIGN'
  )),
  assignment_status TEXT NOT NULL CHECK (assignment_status IN (
    'ACTIVE',
    'RELEASED',
    'REASSIGNED'
  )),
  reason_code TEXT NOT NULL,
  assigned_by_user_id UUID NULL,
  idempotency_key TEXT UNIQUE,
  case_version INTEGER NOT NULL DEFAULT 1,
  created_at TIMESTAMPTZ NOT NULL DEFAULT NOW(),
  released_at TIMESTAMPTZ NULL
);

CREATE INDEX IF NOT EXISTS idx_nyaya_assignments_case_active
  ON app.nyaya_case_assignments (protected_case_id, assignment_status);

CREATE INDEX IF NOT EXISTS idx_nyaya_assignments_officer_active
  ON app.nyaya_case_assignments (officer_user_id, assignment_status);

-- 4. Private Internal Case Notes (ONLY assigned authorized specialist)
CREATE TABLE IF NOT EXISTS app.nyaya_private_case_notes (
  id UUID PRIMARY KEY,
  protected_case_id UUID NOT NULL REFERENCES app.nyaya_protected_cases(id) ON DELETE RESTRICT,
  author_officer_user_id UUID NOT NULL,
  note_text TEXT NOT NULL,
  created_at TIMESTAMPTZ NOT NULL DEFAULT NOW()
);

CREATE INDEX IF NOT EXISTS idx_nyaya_private_notes_case
  ON app.nyaya_private_case_notes (protected_case_id, created_at ASC);

-- 5. Verified Referral Partner Directory (logically separate from app.field_contacts)
-- Synthetic, unverified, inactive, or expired records are NEVER eligible for live referral.
CREATE TABLE IF NOT EXISTS app.nyaya_referral_partners (
  id UUID PRIMARY KEY,
  partner_code TEXT NOT NULL UNIQUE,
  organization_name TEXT NOT NULL,
  partner_class TEXT NOT NULL CHECK (partner_class IN (
    'STATUTORY_AUTHORITY',
    'SUPPORT_PARTNER'
  )),
  authority_type TEXT NOT NULL,
  can_determine_legal_outcome BOOLEAN NOT NULL DEFAULT false,
  legal_jurisdiction TEXT NOT NULL,
  geographic_coverage JSONB NOT NULL DEFAULT '[]'::jsonb,
  complaint_types_handled JSONB NOT NULL DEFAULT '[]'::jsonb,
  eligibility_requirements TEXT NOT NULL DEFAULT '',
  authorized_referral_channels JSONB NOT NULL DEFAULT '[]'::jsonb,
  official_email TEXT NULL,
  official_phone TEXT NULL,
  escalation_contact TEXT NULL,
  source_url TEXT NULL,
  verification_document_ref TEXT NULL,
  verification_status TEXT NOT NULL DEFAULT 'UNVERIFIED' CHECK (
    verification_status IN ('UNVERIFIED', 'PENDING_REVIEW', 'VERIFIED', 'EXPIRED', 'REJECTED')
  ),
  verified_at TIMESTAMPTZ NULL,
  expires_at TIMESTAMPTZ NULL,
  is_active BOOLEAN NOT NULL DEFAULT false,
  data_origin TEXT NOT NULL DEFAULT 'SYNTHETIC_DEMO' CHECK (
    data_origin IN ('SYNTHETIC_DEMO', 'VERIFIED_REAL')
  ),
  created_at TIMESTAMPTZ NOT NULL DEFAULT NOW(),
  updated_at TIMESTAMPTZ NOT NULL DEFAULT NOW(),
  -- Support partners can NEVER be flagged as capable of determining legal outcomes
  CONSTRAINT nyaya_partner_support_no_legal_authority_chk
    CHECK (partner_class <> 'SUPPORT_PARTNER' OR can_determine_legal_outcome = false)
);

CREATE INDEX IF NOT EXISTS idx_nyaya_partners_class_active
  ON app.nyaya_referral_partners (partner_class, verification_status, is_active, data_origin);

-- 6. Referral Partner Audit Logs
CREATE TABLE IF NOT EXISTS app.nyaya_partner_audit_logs (
  id UUID PRIMARY KEY,
  partner_id UUID NULL REFERENCES app.nyaya_referral_partners(id) ON DELETE SET NULL,
  action TEXT NOT NULL,
  actor_user_id UUID NULL,
  summary TEXT NOT NULL,
  metadata JSONB NOT NULL DEFAULT '{}'::jsonb,
  created_at TIMESTAMPTZ NOT NULL DEFAULT NOW()
);

-- 7. Strict Row-Level Security (FORCE RLS on all Module 2 tables)
ALTER TABLE app.nyaya_officer_profiles ENABLE ROW LEVEL SECURITY;
ALTER TABLE app.nyaya_officer_profiles FORCE ROW LEVEL SECURITY;

ALTER TABLE app.nyaya_case_conflicts ENABLE ROW LEVEL SECURITY;
ALTER TABLE app.nyaya_case_conflicts FORCE ROW LEVEL SECURITY;

ALTER TABLE app.nyaya_case_assignments ENABLE ROW LEVEL SECURITY;
ALTER TABLE app.nyaya_case_assignments FORCE ROW LEVEL SECURITY;

ALTER TABLE app.nyaya_private_case_notes ENABLE ROW LEVEL SECURITY;
ALTER TABLE app.nyaya_private_case_notes FORCE ROW LEVEL SECURITY;

ALTER TABLE app.nyaya_referral_partners ENABLE ROW LEVEL SECURITY;
ALTER TABLE app.nyaya_referral_partners FORCE ROW LEVEL SECURITY;

ALTER TABLE app.nyaya_partner_audit_logs ENABLE ROW LEVEL SECURITY;
ALTER TABLE app.nyaya_partner_audit_logs FORCE ROW LEVEL SECURITY;

-- Private notes: ONLY the assigned active authorized officer may read their case's notes
DROP POLICY IF EXISTS nyaya_private_notes_assigned_select ON app.nyaya_private_case_notes;
CREATE POLICY nyaya_private_notes_assigned_select
  ON app.nyaya_private_case_notes
  FOR SELECT
  TO authenticated
  USING (
    EXISTS (
      SELECT 1 FROM app.nyaya_case_assignments a
      WHERE a.protected_case_id = nyaya_private_case_notes.protected_case_id
        AND a.officer_user_id = auth.uid()
        AND a.assignment_status = 'ACTIVE'
    )
    AND EXISTS (
      SELECT 1 FROM app.nyaya_officer_profiles op
      WHERE op.officer_user_id = auth.uid()
        AND op.is_active = true
        AND op.can_handle_sensitive_cases = true
    )
  );

-- Directory read: authorized sensitive-case officers or directory managers (NO complaint access implied)
DROP POLICY IF EXISTS nyaya_partners_authorized_select ON app.nyaya_referral_partners;
CREATE POLICY nyaya_partners_authorized_select
  ON app.nyaya_referral_partners
  FOR SELECT
  TO authenticated
  USING (
    EXISTS (
      SELECT 1 FROM app.nyaya_officer_profiles op
      WHERE op.officer_user_id = auth.uid()
        AND op.is_active = true
        AND (op.can_handle_sensitive_cases = true OR op.can_manage_directory = true)
    )
  );
