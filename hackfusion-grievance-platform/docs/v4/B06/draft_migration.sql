-- DRAFT SQL (B06 — Frozen Coverage Snapshots)
-- For Developer A review, numbering, and publication under supabase/migrations/.

CREATE TABLE IF NOT EXISTS app.v4_coverage_snapshots (
    snapshot_id TEXT PRIMARY KEY,
    cycle_id TEXT NOT NULL REFERENCES app.v4_consultation_cycles(cycle_id) ON DELETE RESTRICT,
    evidence_version INTEGER NOT NULL CHECK (evidence_version >= 1),
    due_at TIMESTAMPTZ NOT NULL,
    frozen_at TIMESTAMPTZ NOT NULL DEFAULT now(),
    eligible_cohort_count INTEGER NOT NULL CHECK (eligible_cohort_count >= 0),
    contacted_count INTEGER NOT NULL CHECK (contacted_count >= 0),
    delivered_count INTEGER NOT NULL CHECK (delivered_count >= 0),
    responded_count INTEGER NOT NULL CHECK (responded_count >= 0),
    confirmed_count INTEGER NOT NULL CHECK (confirmed_count >= 0),
    partial_count INTEGER NOT NULL CHECK (partial_count >= 0),
    denied_count INTEGER NOT NULL CHECK (denied_count >= 0),
    unsure_count INTEGER NOT NULL CHECK (unsure_count >= 0),
    invalid_count INTEGER NOT NULL CHECK (invalid_count >= 0),
    timed_out_count INTEGER NOT NULL CHECK (timed_out_count >= 0),
    unreachable_count INTEGER NOT NULL CHECK (unreachable_count >= 0),
    coverage_ratio DOUBLE PRECISION NULL,
    unresolved_segments TEXT[] NOT NULL DEFAULT ARRAY[]::TEXT[],
    read_only_counters BOOLEAN NOT NULL DEFAULT true CHECK (read_only_counters = true)
);

ALTER TABLE app.v4_coverage_snapshots ENABLE ROW LEVEL SECURITY;
ALTER TABLE app.v4_coverage_snapshots FORCE ROW LEVEL SECURITY;
