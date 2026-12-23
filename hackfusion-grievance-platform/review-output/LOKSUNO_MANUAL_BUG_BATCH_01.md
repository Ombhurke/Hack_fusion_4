# LokSuno — Manual Testing Bug Fix Batch 01 (Consolidated Final Report)

**Branch:** `integration-loksuno-ai` (local only — **not pushed**)
**Base Commits:** `e90dce2`, `fed14bb`, `64f757b` + consolidated completion commits below
**Date:** 2026-12-23
**AI Employee Scope:** Unchanged (`D001`, `D002`, `D005`, `D007`; 16 remaining departments operate through standard human workflows)
**Hosted DB Mutations:** None (offline/local preparation only; migrations require explicit authorization)

---

## 1. Consolidated Issue Ledger (B01–B10)

| ID | Original Symptom | Confirmed Root Cause | Previous Fix | Remaining Gap Found | Final Correction | Verification | Remaining External Dependency |
|---|---|---|---|---|---|---|---|
| **B01** | Draft reply contradicted `photo_choice` UI; *"I have no photo"* triggered upload | `ready_to_prefill=True` emitted alongside `prompt_evidence_upload`; regex matched `"photo"` inside negations | Added `lifecycle_stage`, `evidence_policy`, and `classifyEvidenceChoice()` | `assess_evidence_policy()` relied purely on keyword lists instead of model-first interpretation & mixed-complaint hazard checks | Added `evidence_policy_hint` / `evidence_reason` to `SupportLLMResponse` & `guardrails.py`; updated `assess_evidence_policy()` to prioritize model hints AND keep visual evidence helpful when mixed hazards (e.g., outage + fallen pole) appear | `test_b01_*` + `evidenceDecision.test.ts` + `agentGrievanceDrafting.test.tsx` | Live authenticated browser QA |
| **B02** | Nanded-only branding, hardcoded defaults, 16-taluka restriction | Hardcoded `"Nanded Municipal Corporation"`, `deployment_district_name="Nanded"`, `home_district_name="Nanded"`, `_NANDED_TALUKAS`, `FALLBACK_TALUKA_OPTIONS` | Added 36 districts JSON + neutral branding + dry-run importer | `citizen.py` & `config.py` still defaulted to `"Nanded"`; `catalog_drafting.py` still had `_NANDED_TALUKAS`; `supportCompanionTypes.ts` still had `FALLBACK_TALUKA_OPTIONS`; importer lacked real `--subdistricts-file` / `--ulbs-file` data & code | Acquired real LGD extracts (`355` subdistricts/talukas across 34 districts + `406` ULBs with Marathi names); implemented CSV/JSON `--subdistricts-file` & `--ulbs-file` in `import_maharashtra_jurisdictions.py`; removed `_NANDED_TALUKAS`, `FALLBACK_TALUKA_OPTIONS`, `config.py` & `citizen.py` `"Nanded"` defaults; integrated full 355-taluka duplicate-safe matching in `catalog_drafting.py` | Dry-run importer (`valid=true`, `0` errors) + `test_b02_*` (duplicate `Khed` disambiguation, `अचलपूर` ULB, renamed districts, outside-MH) | Apply migration `20261223000100` & run `--apply`; village extract (`4-village.csv.zip`) & non-Nanded polygon boundaries |
| **B03** | Multi-question query ignored resolution proof & exposed `TRIAGE_PENDING` | `orchestrator.py` unconditionally early-returned `format_personal_grievance_card()`; raw enums printed | Removed early return; added `detect_query_facets()`, localized labels, `"late"`/`"latest"` fix | `target_proof_items = (resolved_items + closed_items)[:5]` truncated aggregates to 5; `get_resolution_evidence_summary()` queried `overview.resolution_evidence` (nonexistent on `ResolutionFeedbackOverviewResponse`) | Replaced with **single batched RLS query** against authoritative `app.grievance_resolution_attempts` + `app.grievance_lifecycle_evidence` (`RESOLUTION_EVIDENCE`, `FINALIZED`, `deleted_at IS NULL`, checking `lifecycle_tables_available(conn)`); aggregates over **all** matching resolved/closed cases (`per_case` display capped at 5); handles `partial`/`unavailable`/`failed` honestly; runs on `by_reference` & `latest` too | `test_b03_*` (8 resolved cases: 5 with proof, 3 without; 7/8 partial failure; HI/MR localization; `test_ai_support_agent_e2e.py`) | Apply migration `20261212000100` on hosted DB for live proof queries |
| **B04** | Incorrect answer that submitted grievances cannot be edited | Knowledge base omitted LokSuno's `correction_service.py` workflow | Added `guide-corrections-disputes-lifecycle` (EN/HI/MR) | Knowledge articles alone couldn't tell eligibility for a specific submitted grievance | Added read-only RLS `get_grievance_action_eligibility()` querying real status + pending `app.grievance_correction_requests` + active `app.grievance_disputes`; attached on `by_reference` and `latest` lookups and surfaced in `summarize_unanswered_facets()` | `test_b04_by_reference_returns_action_eligibility_and_proof` | None (read-only query uses existing tables) |
| **B05** | On-page AI guide request triggered unrelated tour/FAQ | `quickActions.find((q) => q.tourId)?.tourId` arbitrary fallback; `/assistant` missing from `pageContext.ts` & `APP_PAGE_DIRECTORY` | Removed arbitrary fallback; added `/assistant`, `/assistant/voice`, on-page guidance preference, target visibility/enabled checks | Verified intact alongside model-first guidance | Verified via `test_b05_*`, `evidenceDecision.test.ts`, `dynamicGuideEngine.test.ts`, `tourEngine.test.ts` | Clean | Live browser spotlight verification |
| **B06** | Officer portal flashed full skeleton on navigation | `OfficerRouteGuard` reset to `'checking'` on every auth event for same user; `RouteLoadingFallback` dropped supervisor items | Added TTL user-keyed cache + silent same-user re-verification | `OfficerRouteGuard.tsx` produced 2 ESLint `react-refresh` warnings from helper exports | Extracted `officerScopeCache.ts` (clean separation, sign-out & user-switch invalidation); updated all 8 callers; **0 ESLint warnings** | `officerScopeCache.test.ts` + `officerRouteGuard.test.tsx` + `eslint .` (`0 errors, 0 warnings`) | Live authenticated browser waterfall measurement |
| **B07** | Supervisor nav (`Team`, `Agent Ops`) vanished on secondary pages | `WorkspaceShell` restored only `Team`; 7 secondary pages omitted `{ isSupervisor }` | Restored both `Team` & `Agent Ops` in `WorkspaceShell`; propagated `{ isSupervisor }` across every `getOfficerNavItems(...)` caller | Verified clean across full frontend suite | Verified via `phase2RoutingAndGuards.test.tsx`, `officerPortalIntegration.test.tsx`, `officerPhase3Workspace.test.tsx` | Clean | None |
| **B08** | Officer AI Companion showed `"Unavailable"` on active published employees | `derive_staff_runtime_health()` returned `"unavailable"` whenever `not connectors` | Changed to return `"healthy"` when `model_configured=True` | **Over-claim:** static config alone is NOT a verified healthy runtime! | Updated `derive_staff_runtime_health()` to return `status="unverified"`, `source="unverified_configuration"` when published + model configured without a persisted health check (`Configured (Unverified)` badge in UI); `"healthy"` reserved exclusively for `persisted_health_check`; `"unavailable"` only when unpublished or model missing | `test_b08_runtime_health_reports_unverified_without_persisted_check` + `OfficerAiCapabilitiesPage.tsx` | Real persisted provider health telemetry |
| **B09** | Contradictory replies, leaked enums, false submission claims, disabled targets | No pre-return validation before `_node_commit_turn` | Added zero-extra-LLM-call `validate_and_reconcile_turn_response()` | Verified with model-first evidence policy & batched proof summaries | Clean | `test_b01_and_b09_*`, `test_b09_*`, full backend pytest | None |
| **B10** | Incomplete regression coverage (only 7 frontend files, partial backend rerun) | Missing edge cases (>5 resolved, mixed visual/non-visual, duplicate MH talukas, honest health, scope cache) | Initial tests written | Required full backend & full frontend suites + missed edge cases | Added all missing tests and ran **100% full backend `pytest`**, **100% full `ruff`**, **100% full `eslint`**, **100% full `vitest`**, and **full `tsc -b && vite build`** | All green (see Section 5) | Authenticated browser QA |

---

## 2. Maharashtra Administrative Coverage Matrix

| Level | Dataset File | Verified Local Count | Parent Coverage | Hosted DB Applied? |
|---|---|---:|---|---|
| State (`STATE-MH`, LGD `27`) | `data/geospatial/maharashtra_districts_lgd.json` | **1** | — | No (pending approval) |
| Districts (`DIST-MH-*`) | `data/geospatial/maharashtra_districts_lgd.json` | **36** | 36/36 → State `27` | No (pending approval) |
| Subdistricts / Talukas (`SUBDIST-MH-*`) | `data/geospatial/maharashtra_subdistricts_lgd.json` | **355** | 355/355 → 34 districts *(Mumbai City/Suburban have 0 rural subdistricts in LGD extract)* | No (pending approval) |
| Municipal Corporations | `data/geospatial/maharashtra_ulbs_lgd.json` | **27** | Included in 404/406 single-district links | No (pending approval) |
| Municipal Councils / Municipalities | `data/geospatial/maharashtra_ulbs_lgd.json` | **248** | Included in 404/406 single-district links | No (pending approval) |
| Nagar / Town Panchayats | `data/geospatial/maharashtra_ulbs_lgd.json` | **131** | Included in 404/406 single-district links | No (pending approval) |
| Multi-district Overlapping ULBs | `data/geospatial/maharashtra_ulbs_lgd.json` | **2** | `Dahanu` (`497`,`665`), `PALUS` (`493`,`494`) preserved without false single parent | No |
| Verified Taluka Polygon Boundaries | `data/geospatial/nanded_talukas_verified.geojson` | **16** | **Nanded district only** | Existing |
| Villages / Towns | Not yet bundled | **0** | Awaits bulk `4-village.csv.zip` extract (`~12.9 MB`) | No |

- **Data Source:** Local Government Directory (`https://lgdirectory.gov.in/`) via open mirror `planemad/india-local-government-directory` (`administrative/3-subdistrict.csv`, `municipal/urban-local-body.csv`, `municipal-directory.csv`), snapshot date **2022-03-11**, license **Government Open Data License – India (OGDL-India)**. Post-2022 official Maharashtra district renames (`Ahilyanagar` `466`, `Chhatrapati Sambhajinagar` `469`, `Dharashiv` `488`) are applied with historical aliases preserved.
- **Duplicate taluka names across districts detected & disambiguated:** `akola`, `ashti`, `kalamb`, `karanja`, `karjat`, `khed`, `malegaon`.

---

## 3. Required Migrations & Import Commands

*(Run only with explicit operator authorization against hosted Supabase.)*

1. Apply pending SQL migrations in order in Supabase SQL Editor:
   - `supabase/migrations/20261221000100_d3_operations_authority_sla_and_idempotency.sql`
   - `supabase/migrations/20261222000100_d1_agent_memory_and_feedback.sql`
   - `supabase/migrations/20261223000100_maharashtra_jurisdiction_expansion.sql` *(additive; preserves all existing Nanded rows & UUIDs)*
2. Validate locally (dry-run default):
   ```powershell
   python backend/scripts/import_maharashtra_jurisdictions.py
   ```
3. Apply idempotently (requires `SUPABASE_MIGRATION_DATABASE_URL`):
   ```powershell
   python backend/scripts/import_maharashtra_jurisdictions.py --apply
   ```

---

## 4. Role-Based Route Accessibility Summary

- **Public:** `/`, `/services`, `/track`, `/help`, `/accessibility`, `/policies/*`, `/trace/:token`
- **Citizen (`CitizenRouteGuard`):** `/portal`, `/assistant`, `/assistant/voice`, `/portal?view=new_grievance`, `/portal?view=my_grievances`, `/portal/grievances/:ref`, `/citizen/map`, `/citizen/settings`
- **Officer (`OfficerRouteGuard`):** `/officer`, `/officer/grievances`, `/officer/grievances/:ref`, `/officer/ai`, `/officer/insights`, `/officer/escalations`, `/officer/corrections`, `/officer/calendar`, `/officer/audit`, `/officer/settings`
- **Supervisor (`OfficerRouteGuard` + `SupervisorRouteGuard`):** `/officer/team`, `/officer/ai-supervisor`, `/officer/ai/operations`
- **Admin (`useAdminSessionGate`):** `/admin/operations`, `/admin/ai-employees`, `/admin/departments`, `/admin/departments/:key`, `/admin/people`, `/admin/governance`, `/admin/settings`

*(Every `getOfficerNavItems(...)` caller in `frontend/src/` propagates supervisor context via `useStaffScope()` or `getCachedOfficerIsSupervisor()` from `officerScopeCache.ts`.)*

---

## 5. Complete Final Regression Results

- **Maharashtra Importer Dry-Run:** `valid=true`, `state_count=1`, `district_count=36`, `subdistrict_count=355`, `ulb_count=406`, `duplicate_codes=[]`, `duplicate_lgd_codes=[]`, `missing_parent_refs=[]`, `errors=[]`.
- **Backend Ruff (13 touched files):** `All checks passed!`
- **FULL Backend `pytest -q`:** **`588 passed, 15 skipped, 0 failed`** (`58` warnings, `132.26s`).
- **FULL Frontend `pnpm lint` (`eslint .`):** **`0 errors, 0 warnings`**.
- **FULL Frontend `pnpm build` (`tsc -b && vite build`):** **`✓ built`** cleanly (`373` modules).
- **FULL Frontend `vitest run --pool=forks`:** **`94/94 test files, 341/341 tests passed`** (`137.09s`, including `hardcodedStrings.test.ts` `43/43` & `i18n.test.ts` `9/9`).

*(Live authenticated browser network waterfall & visual QA were **not** executed in this environment; all frontend verification above is automated Vitest/jsdom + ESLint + TypeScript + Vite build.)*

---

## 6. Manual Retesting Checklist

1. **B01:** Report pure power outage → skips photo stall. Report power outage + fallen electric pole → offers optional photo with non-contradictory copy. Reply *"I have no photo"* → declines cleanly.
2. **B02:** Check header/login/sidebar → `"Maharashtra Civic Services"`. Test `"Pune"`, `"Nagpur"`, `"Ahmednagar"`, `"Aurangabad"`, `"Khed"` (ambiguous), `"Khed, Pune"` (resolved), `"अचलपूर"` (ULB), and `"Delhi"` (outside MH).
3. **B03:** Ask about >5 resolved grievances + proofs → aggregate counts cover all cases; `TRIAGE_PENDING` never leaks; failed/unavailable evidence lookup never claims zero proof exists.
4. **B04:** Ask *"Can I edit LS-..."* on a submitted, pending-correction, and closed grievance → verify exact DB-backed eligibility answer.
5. **B05:** On `/assistant`, ask *"Can you guide me through the page about how to use AI?"* → stays on-page (no `/help` redirect or unrelated tour).
6. **B06/B07:** Switch across all officer & supervisor pages → verify no full-screen flash, `Team` + `Agent Ops` remain visible for supervisors, and signing out clears cached scope.
7. **B08:** Open `/officer/ai` → published employee without persisted connector/health checks displays `Configured (Unverified)` (not misleadingly `Verified Healthy` or `Unavailable`); composer remains usable when history fails to load.
