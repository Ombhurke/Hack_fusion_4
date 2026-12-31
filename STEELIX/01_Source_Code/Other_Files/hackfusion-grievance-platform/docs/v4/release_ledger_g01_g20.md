# LokSuno v4.1 Release Ledger (G01 - G20 & X21 - X30)

> Honest verification ledger: local unit/service tests establish domain & contract proofs cleanly; isolated remote PostgreSQL, external LangSmith remote link, and browser E2E checks remain marked **UNVERIFIED_LIVE** until B09/B10/isolated staging runs complete.

| Gate | Owner / Check | Branch Status (`jk-verified`) | Evidence Scope |
|---|---|---|---|
| G01 | A03 / B02 | PASSED_LOCAL | `tests/v4/A03/` (vague/no-photo intake, low-accuracy GPS, privacy blocks) |
| G02 | A08 / B10 | PASSED_LOCAL | `tests/v4/A08/` (`R08`, `InMemoryDigitalRecordStore` write + readback + `AI_SYSTEM`) |
| G03 | A03 / A08 | PASSED_LOCAL | `tests/v4/A03/` & `tests/v4/A08/` (`R01` holds sensitive high-confidence cases) |
| G04 | A05 / A07 | PASSED_LOCAL | `tests/v4/A05/` (all 4 depts, expired/future/revoked contracts) |
| G05 | B02 / B03 | UNVERIFIED_LIVE | Awaits Developer B B02/B03 integration |
| G06 | A08 / B07 | PASSED_LOCAL | `tests/v4/A08/` (evidence x citizen consultation matrix) |
| G07 | B05 / A02 | PASSED_LOCAL_TIMER | `tests/v4/A02/` timer/wake engine tested; awaits B05 calendar |
| G08 | B06 / A04 | PASSED_LOCAL_INCIDENT | `tests/v4/A04/` shared incidents tested; awaits B06 aggregation |
| G09 | B07 / A08 | PASSED_LOCAL | `tests/v4/A08/` (`R06` expired & conflicted `C5ReviewDecisionReceipt`) |
| G10 | A09 / B10 | PASSED_LOCAL | `tests/v4/A09/` (`contest` vs `municipality`, replay, epoch bump) |
| G11 | A09 / B09 | PASSED_LOCAL | `tests/v4/A09/` (`select_reassignment_target` exclusions & queue fallback) |
| G12 | A07 / A02 | PASSED_LOCAL | `tests/v4/A07/` (crash recovery, UNCERTAIN reconcile, single effective send) |
| G13 | A02 / A10 | PASSED_LOCAL | `tests/v4/A02/` & `tests/v4/A10/` (100+ concurrent jobs across workers) |
| G14 | A04 / A03 | PASSED_LOCAL | `tests/v4/A04/` (atomic pair merge, distinct defect isolation) |
| G15 | B08 / A09 | PASSED_LOCAL_LINK | `tests/v4/A09/` non-fanout recurrence linking; awaits B08 detector |
| G16 | B10 / B09 | UNVERIFIED_LIVE | Awaits B09 shell registration & B10 browser suite |
| G17 | B04 / A08 | PASSED_LOCAL_INTENTS | `tests/v4/A08/` emits C7 notice intents; awaits B04 delivery retry |
| G18 | A10 / B10 | PENDING_REMOTE_LINK | `tests/v4/A10/` stub export + offline retry verified; live URL needs B10 |
| G19 | A01 / A10 | PASSED_LOCAL_MANIFEST | `docs/v4/migration_manifest.json` verified 20261226000100..900 |
| G20 | A10 / B10 | PASSED_LOCAL | `tests/v4/A10/` measured telemetry, token/cost budget manual fallback |
