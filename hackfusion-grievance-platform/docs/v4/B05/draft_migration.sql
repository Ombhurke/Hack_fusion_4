-- DRAFT SQL (B05 — Seven-Day Citizen Consultation Rounds)
-- For Developer A review, numbering, and publication under supabase/migrations/.

CREATE TABLE IF NOT EXISTS app.v4_consultation_cycles (
    cycle_id TEXT PRIMARY KEY,
    grievance_id UUID NOT NULL REFERENCES app.grievances(id) ON DELETE RESTRICT,
    attempt_number INTEGER NOT NULL CHECK (attempt_number >= 1),
    epoch INTEGER NOT NULL CHECK (epoch >= 1),
    evidence_version INTEGER NOT NULL CHECK (evidence_version >= 1),
    prior_cycle_id TEXT NULL REFERENCES app.v4_consultation_cycles(cycle_id),
    eligible_case_ids TEXT[] NOT NULL,
    calendar_version TEXT NOT NULL DEFAULT 'ist-gregorian-v1',
    notice_verified_at TIMESTAMPTZ NOT NULL,
    proof_accessible_at TIMESTAMPTZ NOT NULL,
    official_sla_due_at TIMESTAMPTZ NOT NULL,
    acknowledgement_due_at TIMESTAMPTZ NOT NULL,
    committed_completion_at TIMESTAMPTZ NOT NULL,
    citizen_due_at TIMESTAMPTZ NOT NULL,
    status TEXT NOT NULL CHECK (status IN ('ACTIVE', 'REPLACED', 'EXPIRED', 'CLOSED')),
    created_at TIMESTAMPTZ NOT NULL DEFAULT now()
);

CREATE UNIQUE INDEX IF NOT EXISTS idx_v4_active_cycle_per_attempt
    ON app.v4_consultation_cycles (grievance_id, attempt_number)
    WHERE status = 'ACTIVE';

CREATE TABLE IF NOT EXISTS app.v4_consultation_replies (
    reply_id TEXT PRIMARY KEY,
    cycle_id TEXT NOT NULL REFERENCES app.v4_consultation_cycles(cycle_id) ON DELETE RESTRICT,
    grievance_id UUID NOT NULL REFERENCES app.grievances(id) ON DELETE RESTRICT,
    owner_user_id UUID NOT NULL,
    epoch INTEGER NOT NULL CHECK (epoch >= 1),
    outcome TEXT NOT NULL CHECK (outcome IN ('confirm', 'partial', 'unresolved', 'unsure')),
    server_received_at TIMESTAMPTZ NOT NULL DEFAULT now(),
    is_late BOOLEAN NOT NULL DEFAULT false,
    is_effective BOOLEAN NOT NULL DEFAULT true,
    counter_evidence_package_id TEXT NULL,
    segment_hint TEXT NULL,
    note TEXT NULL
);

ALTER TABLE app.v4_consultation_cycles ENABLE ROW LEVEL SECURITY;
ALTER TABLE app.v4_consultation_cycles FORCE ROW LEVEL SECURITY;
ALTER TABLE app.v4_consultation_replies ENABLE ROW LEVEL SECURITY;
ALTER TABLE app.v4_consultation_replies FORCE ROW LEVEL SECURITY;
