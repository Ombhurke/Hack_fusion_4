# A08 Canonical Decision Engine Handoff (Developer A)

- **Branch / Ticket**: `jk-verified` / **A08** (Phase 4 / M6, CP14-15, G02, G03, G06, X23, X30)
- **Owned Paths Delivered**:
  - `supabase/migrations/20261226000700_v4_a08_canonical_decision_engine.sql` (`app.v4_decision_packets`, `app.v4_decision_commits`, `app.v4_digital_corrections` with `FORCE ROW LEVEL SECURITY`)
  - `backend/app/features/v4_decisions/` (`_contracts_bridge.py`, `schemas.py`, `rules.py`, `service.py`, `__init__.py`)
  - `backend/app/features/status_transitions/v4_decision_adapter.py` (additive O3 adapter)
  - `frontend/src/features/v4-decision/` (`types.ts`, `V4DecisionPanel.tsx`, `index.ts`, `v4Decision.test.tsx`)
  - `backend/tests/v4/A08/test_a08_canonical_decision_engine.py`

## Verification Summary
- Pure ordered rule evaluator (`R00-R10` & `R99`) collects all active blockers (`required_fact` + `way_out`) and picks highest-priority controlling rule deterministically.
- `CanonicalDecisionEngine.commit` acquires canonical `case -> outbox` locks via `CanonicalLockManager`, re-reads authoritative state in-transaction (`state_reloader`), enforces `R00` fail-closed on stale epoch/scope/authority, enforces `R06` via `verify_c5_review_against_packet`, enforces `X23` (sole silent never implies agreement) and `X30` (`R07` bound to exact `evidence_version`, preserving `retained_timeout_receipt`), enforces `G02` `AI_SYSTEM` digital correction + independent `read_back()` check, enforces `G03` holding sensitive high-confidence cases (`R01`), and supports exact idempotent replay alongside C6 `resolution_identity_id` + C7 notice intent emission.
- UI (`V4DecisionPanel`) renders plain-English blockers and clears, retained timeout provenance, and starts explicit human approval unchecked (`false` default).
