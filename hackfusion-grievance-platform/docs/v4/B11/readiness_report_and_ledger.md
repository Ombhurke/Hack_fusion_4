# LokSuno v4.1 — B11 Joint Readiness Report & G01–G20 / X21–X30 Ledger

- **Branch:** `feat/v4-b-sprint` (isolated worktree from `origin/jk-verified @ 624cc44`; shared `master` checkout untouched at `d118e70`)
- **Contract Version:** `contracts/v4` `1.0.0` (Developer A signed C1–C7 package)
- **Overall Classification:** **READY_FOR_INTEGRATION_REVIEW (Fixture-Verified)** — NOT yet merged into `master`, NOT deployed, NOT live-verified on isolated PostgreSQL / remote LangSmith / live SMTP / live multimodal vision.

## Release Ledger (G01–G20)

| Gate | Owner / Check | Status | Evidence |
|---|---|---|---|
| G01 | A03 / B02 | PASSED_LOCAL | `tests/v4/B02/` no-photo intake accepted, unsupported completion stays `insufficient`; `tests/v4/A03/` |
| G02 | A08 / B10 | PASSED_LOCAL | `tests/v4/A08/` (`R08` read-back + `AI_SYSTEM`); unverified live DB |
| G03 | A03 / A08 | PASSED_LOCAL | `tests/v4/A03/` & `tests/v4/A08/` (`R01` holds sensitive high-confidence) |
| G04 | A05 / A07 | PARTIAL_WORKTREE | Logic verified; 4 A01/A05/A07 tests fail in clean worktree solely due to missing uncommitted `.xlsx` workbooks |
| G05 | B02 / B03 | PASSED_LOCAL | `tests/v4/B02/` + `tests/v4/B03/` (wrong-case/cycle, quarantine, reuse, redacted public copy); live storage unverified |
| G06 | A08 / B07 | PASSED_LOCAL | `tests/v4/A08/` + `tests/v4/B07/` (evidence × citizen × review matrix) |
| G07 | B05 / A02 | PASSED_LOCAL | `tests/v4/B05/` + `tests/v4/A02/` (7-day IST cycle, exact cutoff, late reply, no SLA reset) |
| G08 | B06 / A04 | PASSED_LOCAL | `tests/v4/B06/` + `tests/v4/A04/` (`4/5` water, `90/10` localized branch, empty/silent/unsure) |
| G09 | B07 / A08 | PASSED_LOCAL | `tests/v4/B07/` + `tests/v4/A08/` (conflict, missing reviewer, digest mismatch, stale invalidation) |
| G10 | A09 / B10 | PASSED_LOCAL | `tests/v4/A09/` (`contest` vs `municipality`, replay, epoch bump); live DB unverified |
| G11 | A09 / B09 | PASSED_LOCAL | `tests/v4/A09/` + `v4-portals/` `V4ReopenAndReassignmentPanel` mounted |
| G12 | A07 / A02 | PASSED_LOCAL | `tests/v4/A07/` + `tests/v4/B04/` (uncertain reconcile, single effective send) |
| G13 | A02 / A10 | PASSED_LOCAL | `tests/v4/A02/` & `tests/v4/A10/` (100+ jobs verified by A) |
| G14 | A04 / A03 | PASSED_LOCAL | `tests/v4/A04/` + `tests/v4/B10/` (shared repair vs separate defect) |
| G15 | B08 / A09 | PASSED_LOCAL | `tests/v4/B08/` + `tests/v4/B10/` (same-segment 10d, adjacent, denied GPS, expiry, candidate-only) |
| G16 | B10 / B09 | PASSED_LOCAL | `v4Portals.test.tsx`, `v4Harness.test.tsx`, `supportResumeContract.test.tsx`, `test_b09_policy_studio.py`; live Playwright 360px/desktop unverified |
| G17 | B04 / A08 | PASSED_LOCAL | `tests/v4/B04/` (trilingual templates, opt-out, frozen revision, sent ≠ delivered) |
| G18 | A10 / B10 | PENDING_REMOTE_LINK | `tests/v4/A10/` stub export verified; remote logged-out trace URL pending staging |
| G19 | A01 / A10 | PASSED_LOCAL_DRAFT | A's `20261226000100..900` + B's draft SQL (`docs/v4/B02`, `B04`, `B05`) awaiting A numbering & isolated Postgres rehearsal |
| G20 | A10 / B10 | PASSED_LOCAL | `tests/v4/A10/` measured telemetry & budget fallback |

## Extended Checks Ledger (X21–X30)

| ID | Owner | Status | Evidence |
|---|---|---|---|
| X21 | B05 | PASSED_LOCAL | `test_x21_exact_cutoff_race_late_reply_and_immediate_denial` |
| X22 | B05 | PASSED_LOCAL | `test_x22_day_five_replacement_creates_fresh_round_without_silent_sla_reset` |
| X23 | A08 | PASSED_LOCAL | `tests/v4/A08/` (sole silent reporter never implies agreement) |
| X24 | B07 | PASSED_LOCAL | `test_x24_second_failed_repair_routes_to_formal_adjudication` |
| X25 | B06 | PASSED_LOCAL | `test_x25_90_positive_and_10_negative_on_one_branch_never_overrides_dissent` |
| X26 | A06 | PASSED_LOCAL | `tests/v4/A06/` (DAG prerequisite enforcement) |
| X27 | B03 | PASSED_LOCAL | `test_x27_different_road_cropped_old_photo_poor_lighting_and_partial_repair` |
| X28 | B02 | PASSED_LOCAL | `test_x28_reuse_distinguishes_approved_shared_repair_from_unrelated_case` |
| X29 | A09 | PASSED_LOCAL | `tests/v4/A09/` (prior owner accountability/conflict check) |
| X30 | A08 | PASSED_LOCAL | `tests/v4/A08/` (`R07` exception bound to exact `evidence_version`) |

## Required Developer A Steward Patches Before Joint Release (A11 + B11)
1. Register exported routers in `backend/app/main.py`: `app.features.v4_proof.router` and `app.features.v4_studio.router`.
2. Review, number, and publish B draft SQL (`docs/v4/B02/draft_migration.sql`, `docs/v4/B04/draft_migration.sql`, `docs/v4/B05/draft_migration.sql`) inside `supabase/migrations/` and run isolated PostgreSQL RLS tests.
3. Commit or document external path for `LokSuno_Contractors_Template.xlsx` / `LokSuno_Contractors_Synthetic.xlsx` so A01/A05/A07 pass on clean worktrees.
4. Wire live multimodal vision provider, private storage signed URLs, SMTP/Gmail credentials, and isolated staging Postgres + Playwright E2E + remote LangSmith URL before upgrading any gate from `PASSED_LOCAL` to `PASSED_LIVE`.

## Open Reference Dependency
- The *47-page Final Architecture & Reliability Specification v4* PDF referenced on Playbook p. 1 was not present in the workspace; all work follows Playbook V4.1 (`pp. 1–36`), `AGENTS.md`, `README.md`, and `contracts/v4` v1.0.0.
