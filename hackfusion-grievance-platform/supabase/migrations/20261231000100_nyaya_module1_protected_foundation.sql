-- =============================================================================
-- LokSuno Nyaya — Module 1: Protected Grievance Foundation
-- Additive, backward-compatible migration. Zero destructive operations.
-- Preserves all existing records, IDs, categories, departments, and histories.
--
-- ROLLBACK (run manually only if reverting Module 1):
--   DROP TABLE IF EXISTS app.nyaya_protected_review_queue;
--   DROP TABLE IF EXISTS app.nyaya_case_status_history;
--   DROP TABLE IF EXISTS app.nyaya_protected_cases;
--   ALTER TABLE app.grievances
--     DROP COLUMN IF EXISTS nyaya_routing_track,
--     DROP COLUMN IF EXISTS nyaya_concern_labels,
--     DROP COLUMN IF EXISTS nyaya_safety_level,
--     DROP COLUMN IF EXISTS nyaya_protected_case,
--     DROP COLUMN IF EXISTS nyaya_requires_confidential_review;
-- =============================================================================

-- 1. Additive routing metadata columns on existing app.grievances
ALTER TABLE app.grievances
  ADD COLUMN IF NOT EXISTS nyaya_routing_track TEXT NOT NULL DEFAULT 'ORDINARY_MUNICIPAL',
  ADD COLUMN IF NOT EXISTS nyaya_concern_labels JSONB NOT NULL DEFAULT '[]'::jsonb,
  ADD COLUMN IF NOT EXISTS nyaya_safety_level TEXT NOT NULL DEFAULT 'STANDARD',
  ADD COLUMN IF NOT EXISTS nyaya_protected_case BOOLEAN NOT NULL DEFAULT false,
  ADD COLUMN IF NOT EXISTS nyaya_requires_confidential_review BOOLEAN NOT NULL DEFAULT false;

DO $$
BEGIN
  IF NOT EXISTS (
    SELECT 1 FROM pg_constraint WHERE conname = 'grievances_nyaya_routing_track_chk'
  ) THEN
    ALTER TABLE app.grievances
      ADD CONSTRAINT grievances_nyaya_routing_track_chk
      CHECK (nyaya_routing_track IN (
        'ORDINARY_MUNICIPAL',
        'PROTECTED_MUNICIPAL',
        'SENSITIVE_LEGAL',
        'UNCERTAIN_CONFIDENTIAL_REVIEW'
      ));
  END IF;

  IF NOT EXISTS (
    SELECT 1 FROM pg_constraint WHERE conname = 'grievances_nyaya_safety_level_chk'
  ) THEN
    ALTER TABLE app.grievances
      ADD CONSTRAINT grievances_nyaya_safety_level_chk
      CHECK (nyaya_safety_level IN (
        'STANDARD',
        'ELEVATED',
        'URGENT_ESCALATION'
      ));
  END IF;
END $$;

CREATE INDEX IF NOT EXISTS idx_grievances_nyaya_routing_track
  ON app.grievances (nyaya_routing_track)
  WHERE nyaya_routing_track <> 'ORDINARY_MUNICIPAL';

CREATE INDEX IF NOT EXISTS idx_grievances_nyaya_protected_case
  ON app.grievances (nyaya_protected_case)
  WHERE nyaya_protected_case = true;

-- 2. Durable protected legal/sensitive case record (separate confidentiality boundary)
CREATE TABLE IF NOT EXISTS app.nyaya_protected_cases (
  id UUID PRIMARY KEY,
  grievance_id UUID NULL REFERENCES app.grievances(id) ON DELETE RESTRICT,
  tracking_ref TEXT NOT NULL UNIQUE,
  citizen_user_id UUID NOT NULL,
  routing_track TEXT NOT NULL CHECK (routing_track IN (
    'SENSITIVE_LEGAL',
    'UNCERTAIN_CONFIDENTIAL_REVIEW'
  )),
  automation_tier TEXT NOT NULL DEFAULT 'TIER_3_PROTECTED' CHECK (
    automation_tier = 'TIER_3_PROTECTED'
  ),
  concern_labels JSONB NOT NULL DEFAULT '[]'::jsonb,
  safety_level TEXT NOT NULL CHECK (safety_level IN (
    'STANDARD',
    'ELEVATED',
    'URGENT_ESCALATION'
  )),
  urgent_escalation_required BOOLEAN NOT NULL DEFAULT false,
  lifecycle_state TEXT NOT NULL CHECK (lifecycle_state IN (
    'CONFIDENTIAL_RECEIVED',
    'SAFETY_ASSESSMENT_COMPLETE',
    'QUEUED_FOR_CONFIDENTIAL_REVIEW',
    'URGENT_HUMAN_ESCALATION',
    'CLOSED_BY_AUTHORIZED_REVIEW'
  )),
  requires_confidential_review BOOLEAN NOT NULL DEFAULT true,
  preferred_language TEXT NOT NULL DEFAULT 'en' CHECK (preferred_language IN ('en', 'hi', 'mr')),
  photo_required BOOLEAN NOT NULL DEFAULT false CHECK (photo_required = false),
  gps_required BOOLEAN NOT NULL DEFAULT false CHECK (gps_required = false),
  auto_close_allowed BOOLEAN NOT NULL DEFAULT false CHECK (auto_close_allowed = false),
  auto_dispatch_allowed BOOLEAN NOT NULL DEFAULT false CHECK (auto_dispatch_allowed = false),
  public_feed_visible BOOLEAN NOT NULL DEFAULT false CHECK (public_feed_visible = false),
  contractor_allowed BOOLEAN NOT NULL DEFAULT false CHECK (contractor_allowed = false),
  duplicate_linking_allowed BOOLEAN NOT NULL DEFAULT false CHECK (duplicate_linking_allowed = false),
  voting_allowed BOOLEAN NOT NULL DEFAULT false CHECK (voting_allowed = false),
  external_comms_allowed BOOLEAN NOT NULL DEFAULT false CHECK (external_comms_allowed = false),
  classifier_source TEXT NOT NULL,
  classifier_model_id TEXT NULL,
  policy_reasons JSONB NOT NULL DEFAULT '[]'::jsonb,
  redacted_summary TEXT NOT NULL DEFAULT '',
  confidential_storage_key TEXT NULL,
  idempotency_key TEXT UNIQUE,
  module_version TEXT NOT NULL DEFAULT 'nyaya-m1-v1',
  version INTEGER NOT NULL DEFAULT 1,
  created_at TIMESTAMPTZ NOT NULL DEFAULT NOW(),
  updated_at TIMESTAMPTZ NOT NULL DEFAULT NOW()
);

CREATE INDEX IF NOT EXISTS idx_nyaya_cases_citizen
  ON app.nyaya_protected_cases (citizen_user_id, created_at DESC);

CREATE INDEX IF NOT EXISTS idx_nyaya_cases_track_state
  ON app.nyaya_protected_cases (routing_track, lifecycle_state);

-- 3. Append-only protected case status history (audit trail)
CREATE TABLE IF NOT EXISTS app.nyaya_case_status_history (
  id UUID PRIMARY KEY,
  protected_case_id UUID NOT NULL REFERENCES app.nyaya_protected_cases(id) ON DELETE RESTRICT,
  from_state TEXT NULL,
  to_state TEXT NOT NULL,
  actor_kind TEXT NOT NULL CHECK (actor_kind IN ('citizen', 'system', 'authorized_specialist')),
  actor_user_id UUID NULL,
  reason_code TEXT NOT NULL,
  redacted_note TEXT NOT NULL DEFAULT '',
  created_at TIMESTAMPTZ NOT NULL DEFAULT NOW()
);

CREATE INDEX IF NOT EXISTS idx_nyaya_history_case_time
  ON app.nyaya_case_status_history (protected_case_id, created_at ASC);

-- 4. Durable protected review queue (consumed by Module 2 specialized assignment)
CREATE TABLE IF NOT EXISTS app.nyaya_protected_review_queue (
  id UUID PRIMARY KEY,
  protected_case_id UUID NOT NULL UNIQUE REFERENCES app.nyaya_protected_cases(id) ON DELETE RESTRICT,
  queue_status TEXT NOT NULL DEFAULT 'QUEUED' CHECK (queue_status IN (
    'QUEUED',
    'CLAIMED',
    'ESCALATED',
    'RESOLVED',
    'CLOSED'
  )),
  priority_rank INTEGER NOT NULL DEFAULT 100,
  urgent_flag BOOLEAN NOT NULL DEFAULT false,
  routing_track TEXT NOT NULL CHECK (routing_track IN (
    'SENSITIVE_LEGAL',
    'UNCERTAIN_CONFIDENTIAL_REVIEW'
  )),
  concern_labels JSONB NOT NULL DEFAULT '[]'::jsonb,
  assigned_specialist_id UUID NULL,
  created_at TIMESTAMPTZ NOT NULL DEFAULT NOW(),
  updated_at TIMESTAMPTZ NOT NULL DEFAULT NOW()
);

CREATE INDEX IF NOT EXISTS idx_nyaya_queue_pending
  ON app.nyaya_protected_review_queue (queue_status, urgent_flag DESC, priority_rank ASC, created_at ASC);

-- 5. Strict Row-Level Security (FORCE RLS on all Nyaya tables)
-- Ordinary officers and ordinary platform admins do NOT gain automatic SELECT access.
ALTER TABLE app.nyaya_protected_cases ENABLE ROW LEVEL SECURITY;
ALTER TABLE app.nyaya_protected_cases FORCE ROW LEVEL SECURITY;

ALTER TABLE app.nyaya_case_status_history ENABLE ROW LEVEL SECURITY;
ALTER TABLE app.nyaya_case_status_history FORCE ROW LEVEL SECURITY;

ALTER TABLE app.nyaya_protected_review_queue ENABLE ROW LEVEL SECURITY;
ALTER TABLE app.nyaya_protected_review_queue FORCE ROW LEVEL SECURITY;

-- Citizens may view only their own protected cases
DROP POLICY IF EXISTS nyaya_cases_citizen_select ON app.nyaya_protected_cases;
CREATE POLICY nyaya_cases_citizen_select
  ON app.nyaya_protected_cases
  FOR SELECT
  TO authenticated
  USING (citizen_user_id = auth.uid());

-- Citizens may view status history only for their own protected cases
DROP POLICY IF EXISTS nyaya_history_citizen_select ON app.nyaya_case_status_history;
CREATE POLICY nyaya_history_citizen_select
  ON app.nyaya_case_status_history
  FOR SELECT
  TO authenticated
  USING (
    EXISTS (
      SELECT 1 FROM app.nyaya_protected_cases c
      WHERE c.id = nyaya_case_status_history.protected_case_id
        AND c.citizen_user_id = auth.uid()
    )
  );

-- Review queue is strictly inaccessible to ordinary authenticated users/officers/admins;
-- reserved for backend service role and future Module 2 authorized specialist claim.
DROP POLICY IF EXISTS nyaya_queue_specialist_select ON app.nyaya_protected_review_queue;
CREATE POLICY nyaya_queue_specialist_select
  ON app.nyaya_protected_review_queue
  FOR SELECT
  TO authenticated
  USING (
    COALESCE(auth.jwt() ->> 'nyaya_specialist', 'false') = 'true'
  );
