# A10 Trace Export & Integration Handoff (Developer A)

- **Branch / Ticket**: `jk-verified` / **A10** (Phase 6 / G13, G18-G20)
- **Owned Paths Delivered**:
  - `supabase/migrations/20261226000900_v4_a10_trace_export_and_telemetry.sql` (`app.v4_sanitized_trace_exports`, `app.v4_telemetry_samples` with `FORCE ROW LEVEL SECURITY`)
  - `backend/app/features/v4_telemetry/` (`schemas.py`, `redaction.py`, `service.py`, `__init__.py`)
  - `backend/app/features/department_ai/execution_explorer.py` (`build_unified_v4_trace_view` additive helper preserving existing Explorer routes & public viewer)
  - `.github/workflows/ci.yml` (`ruff check/format` including `../contracts/v4`)
  - `docs/v4/migration_manifest.json` & `docs/v4/release_ledger_g01_g20.md`
  - `frontend/src/features/v4-trace/` (`types.ts`, `V4TraceAndTelemetryPanel.tsx`, `index.ts`, `v4Trace.test.tsx`)
  - `backend/tests/v4/A10/test_a10_trace_export_and_integration.py`

## Verification Summary & Pilot Honesty
- External export (`C7ExternalSanitizedTrace`) blocks non-synthetic/unapproved traces (`BLOCKED_NON_SYNTHETIC`), redacts emails/phones/credentials/GPS/raw reasoning, exports approved synthetic traces cleanly, and retains offline retries without blocking workflows (`PENDING_CONTEST_PROOF`).
- Telemetry strictly measures recorded samples (`p50`, `p95`, attempts, retries, tokens, cost USD, lease health, queue age, budget fallback to manual queue) without fabricating illustrative figures.
- All 9 v4 additive migrations (`20261226000100..20261226000900`) enforce `FORCE ROW LEVEL SECURITY` in `docs/v4/migration_manifest.json`. Remote PostgreSQL, live LangSmith public trace link (`G18`), and browser E2E checks (`G05`, `G16`) remain honestly marked pending B09/B10/staging integration.
