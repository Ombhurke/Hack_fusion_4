# LokSuno — Manual Testing Bug Fix Batch 01 (B01–B10)

**Branch:** `integration-loksuno-ai` (local only — **not pushed**)
**Baseline HEAD:** `9a30402` + preserved 10 uncommitted navigation files
**Date:** 2026-12-23
**AI Employee Scope:** Strictly unchanged (`D001`, `D002`, `D005`, `D007`; 16 remaining departments operate through standard human workflows)
**Hosted DB Mutations:** None (read-only/offline preparation only; migration `20261223000100_maharashtra_jurisdiction_expansion.sql` requires explicit operator approval)

---

## 1. Root Cause Summary (B01–B10)

| ID | Symptom | Root Cause Found | Architectural Fix |
|---|---|---|---|
| **B01** | Sahayak replied that draft was prepared/ready to review below while UI showed `photo_choice` prompt; phrases like *"I have no photo"* triggered upload | `langgraph_agent.py` set `grievance_draft.ready_to_prefill=True` while `client_action='prompt_evidence_upload'` and `still_collecting=True`. `CitizenSupportCompanion.tsx` lines 1539 & 1815 used `/\b(yes|...|upload|photo|image|pic)\b/i`, matching any negation containing `"photo"` as affirmative consent. | Added `assess_evidence_policy()` & `build_draft_evidence_prompt()` in `response_validation.py`, `lifecycle_stage`/`evidence_policy` on `GrievanceDraftProgressState`, non-visual skipping (`optional_not_typical` proceeds directly to review/prefill), and unified negation-aware `classifyEvidenceChoice()` (`evidenceDecision.ts`) shared by text and voice across EN/HI/MR. |
| **B02** | Nanded-only branding, hardcoded `"Nanded"` fallbacks, 16-taluka restriction | Hardcoded `"Nanded Municipal Corporation"` in `LokSunoLogo.tsx`, `WorkspaceShell.tsx`, `CitizenAuthPanel.tsx`, `OfficerSkeleton.tsx`, `App.tsx`; silent `"Nanded"` fallbacks in `drafting_service.py`, `identity_anonymisation/service.py`, `open311/service.py`, `ProfileScreen.tsx`; Nanded-only viewport in `map-config.ts`; no statewide district dataset. | Added authoritative 36-district Maharashtra LGD dataset (`data/geospatial/maharashtra_districts_lgd.json`), `maharashtra_geography.py` (aliases, Devanagari, ambiguous-district handling, outside-MH detection), additive migration `20261223000100`, idempotent dry-run importer `import_maharashtra_jurisdictions.py`, and neutral statewide `"Maharashtra Civic Services"` branding. |
| **B03** | Multi-question status query (*"how many resolved and are there proofs?"*) ignored proof question and exposed raw `TRIAGE_PENDING` | `orchestrator.py` lines 189–191 unconditionally early-returned `format_personal_grievance_card(output)`, discarding `llm_response.reply` and secondary questions. `personal_tools.py` printed raw enum keys and stripped resolution evidence metadata. | Removed unconditional early return in `orchestrator.py`; added `detect_query_facets()`, `localize_status_label()` (EN/HI/MR), `get_resolution_evidence_summary()` (using `feedback_dispute_service`, distinguishing officer resolution proof vs citizen original uploads vs reopened vs lookup failure), and multi-facet `format_personal_grievance_card()`. |
| **B04** | Incorrect answer that submitted grievances cannot be edited | `knowledge_ingestion.py` lacked any document covering LokSuno's existing supervised correction-request workflow (`correction_service.py`), supplementary evidence, clarification replies, or disputes/reopening. | Added `guide-corrections-disputes-lifecycle` (EN/HI/MR) documenting draft editing vs supervised Correction Requests (blocked on `DRAFT`/`CLOSED`, max 1 pending), supplementary evidence, clarification threads, and resolution disputes/reopening; updated `guardrails.py`. |
| **B05** | Asking *"guide me through the page about how to use AI"* on Sahayak triggered unrelated tour/FAQ | `CitizenSupportCompanion.tsx` had `pageMeta.quickActions.find((q) => q.tourId)?.tourId` arbitrary first-match fallback; `pageContext.ts` and `APP_PAGE_DIRECTORY` had no entry for `/assistant` or inline Sahayak controls. | Removed arbitrary first-match `tourId` fallback completely; added `/assistant`, `/assistant/voice`, and `/portal` Sahayak entries to `pageContext.ts` and `app_navigator_agent.py`; added prompt rule preferring on-page guidance and refusing disabled targets / unauthorized `/admin` or `/officer` guidance. |
| **B06** | Officer portal flashed full skeleton / felt like full refresh on navigation | `OfficerRouteGuard.tsx` called `setGuardState('checking')` on every auth callback event even for the same verified user; `App.tsx` `RouteLoadingFallback` rendered `"Nanded Municipal Corporation"` and dropped `Team`/`Agent Ops` without supervisor flag. | Added TTL-scoped, user-keyed in-memory `cachedOfficerScope` in `OfficerRouteGuard.tsx` (invalidated immediately on sign-out or user switch; silent re-verification for same user keeps workspace mounted); exported `getCachedOfficerIsSupervisor()` for `RouteLoadingFallback` and skeleton. |
| **B07** | Supervisor nav items (`Team`, `Agent Ops`) disappeared across secondary officer pages | `WorkspaceShell.tsx` line 143 only restored `Team` (not `Agent Ops`); 7 secondary officer pages + `App.tsx` + `OfficerSkeleton.tsx` called `getOfficerNavItems(...)` without `{ isSupervisor }`. | Preserved all 10 existing uncommitted nav edits, updated `WorkspaceShell.tsx` to consistently restore both `Team` and `Agent Ops` for supervisors, and propagated `{ isSupervisor }` to every remaining `getOfficerNavItems(...)` caller in the repository. |
| **B08** | Officer AI Companion showed `"Unavailable"` even for active, published employees with tools | `backend/app/features/department_ai/validators.py` `derive_staff_runtime_health()` unconditionally returned `status="unavailable"` with `"live task runtime telemetry is not active in Phase 1"` whenever `not connectors`. History fetch errors were mixed into `chatError` without retry. | Updated `derive_staff_runtime_health()` to accept `model_configured` and return `"healthy"` (`Configured & Ready`) when published + model configured + zero failing connectors; separated `historyError` with `Retry History` button in `OfficerAiCapabilitiesPage.tsx` without disabling new conversations. |
| **B09** | Contradictory replies, leaked enums, false submission claims, disabled guide targets | No pre-return consistency check reconciled LLM reply text against actual `client_action`, draft visibility, location confirmation, or DOM target enabled state. | Added lightweight, zero-extra-LLM-call `validate_and_reconcile_turn_response()` in `response_validation.py`, invoked in `langgraph_agent.py` before `_node_commit_turn`. |
| **B10** | Missing behavioural regression coverage for Batch 01 scenarios | No automated tests verified B01–B09 edge cases. | Added `backend/tests/test_batch01_sahayak_and_maharashtra.py` and `frontend/src/features/ai-support/evidenceDecision.test.ts`. |

---

## 2. Exact Files Changed

### Backend (New & Modified)
- `backend/app/features/ai_support/response_validation.py` *(new)*
- `backend/app/features/ai_support/schemas.py`
- `backend/app/features/ai_support/personal_tools.py`
- `backend/app/features/ai_support/orchestrator.py`
- `backend/app/features/ai_support/langgraph_agent.py`
- `backend/app/features/ai_support/app_navigator_agent.py`
- `backend/app/features/ai_support/knowledge_ingestion.py`
- `backend/app/features/ai_support/guardrails.py`
- `backend/app/features/ai_support/catalog_drafting.py`
- `backend/app/features/ai_support/tool_registry.py`
- `backend/app/features/ai_support/skills/grievance_intake_drafting/SKILL.md`
- `backend/app/features/department_ai/validators.py`
- `backend/app/features/department_ai/repository.py`
- `backend/app/features/ai_case/drafting_service.py`
- `backend/app/features/identity_anonymisation/service.py`
- `backend/app/features/open311/service.py`
- `backend/app/db/geospatial/maharashtra_geography.py` *(new)*
- `backend/scripts/import_maharashtra_jurisdictions.py` *(new)*
- `backend/tests/test_batch01_sahayak_and_maharashtra.py` *(new)*

### Data & Migrations (New)
- `data/geospatial/maharashtra_districts_lgd.json` *(new — 36 official LGD districts)*
- `supabase/migrations/20261223000100_maharashtra_jurisdiction_expansion.sql` *(new — additive, **NOT** applied to hosted Supabase)*

### Frontend (Modified & New — includes preserved 10 uncommitted nav files)
- `frontend/src/features/ai-support/evidenceDecision.ts` *(new)*
- `frontend/src/features/ai-support/evidenceDecision.test.ts` *(new)*
- `frontend/src/features/ai-support/pageContext.ts`
- `frontend/src/features/ai-support/CitizenSupportCompanion.tsx`
- `frontend/src/features/ai-support/supportTypes.ts`
- `frontend/src/features/ai-support/agentDraftEngine.ts`
- `frontend/src/features/department-ai/OfficerAiCapabilitiesPage.tsx`
- `frontend/src/features/officer-portal/OfficerRouteGuard.tsx`
- `frontend/src/features/officer-portal/OfficerSkeleton.tsx`
- `frontend/src/features/officer-portal/officerNav.ts` *(preserved & verified)*
- `frontend/src/features/officer-portal/OfficerTeamPage.tsx` *(preserved & verified)*
- `frontend/src/features/officer-portal/OfficerProfileSettingsPage.tsx` *(preserved & verified)*
- `frontend/src/features/officer-portal/OfficerWorkloadCalendar.tsx` *(preserved & verified)*
- `frontend/src/features/officer-portal/AuditComparisonPanel.tsx` *(preserved & verified)*
- `frontend/src/features/officer-portal/OfficerEscalationsReviewPage.tsx`
- `frontend/src/features/officer-portal/DepartmentPerformanceDashboard.tsx`
- `frontend/src/features/officer-portal/DepartmentScorecardsPage.tsx`
- `frontend/src/features/officer-portal/OfficerCorrectionQueuePage.tsx`
- `frontend/src/features/officer-portal/OfficerPivotReportPage.tsx`
- `frontend/src/features/officer-portal/OfficerTrendsPage.tsx`
- `frontend/src/features/officer-portal/OfficerWorkloadDashboard.tsx`
- `frontend/src/features/admin/adminNav.ts` *(preserved & verified)*
- `frontend/src/features/admin/AdminOperationsPage.tsx` *(preserved & verified)*
- `frontend/src/features/location/map-config.ts`
- `frontend/src/features/open311/Open311AdapterSandbox.tsx`
- `frontend/src/features/citizen-portal/ProfileScreen.tsx`
- `frontend/src/components/LokSunoLogo.tsx`
- `frontend/src/components/WorkspaceShell.tsx`
- `frontend/src/components/CitizenAuthPanel.tsx`
- `frontend/src/App.tsx`
- `frontend/src/i18n/locales/en.json`, `hi.json`, `mr.json`
- `frontend/src/features/officer-portal/officerPortalIntegration.test.tsx` *(preserved)*
- `frontend/src/routes/phase2RoutingAndGuards.test.tsx` *(preserved)*

---

## 3. Graph Behaviour Before vs After

- **Before:**
  - `SupportTurnGraph` → `_compose_reply()` returned raw `format_personal_grievance_card()` on ANY personal lookup, discarding secondary answers and printing `TRIAGE_PENDING`.
  - Drafting set `ready_to_prefill=True` simultaneously with `prompt_evidence_upload` and `still_collecting=True`, letting `llm_response.reply` tell citizens to review details below while UI showed a photo prompt.
  - Navigation picked `pageMeta.quickActions.find((q) => q.tourId)?.tourId` even on unrelated `/assistant` queries.
  - Photo consent regex matched `"I have no photo"` as `accept`.
- **After:**
  - `SupportTurnGraph` computes `evidence_policy` (`optional_not_typical` vs `optional_helpful`) and explicit `lifecycle_stage` (`gathering_info` → `awaiting_location_confirmation` → `optional_evidence_decision` → `ready_to_review`).
  - `_compose_reply()` answers all detected facets (`count`, `resolved`, `resolution_proof`, `reopened`, `overdue`, `clarification`, `edit_correction`, `dispute`) with localized status labels and merges grounded knowledge replies when compound questions occur.
  - `validate_and_reconcile_turn_response()` runs deterministically before `_node_commit_turn` (0 extra LLM calls) to guard contradictions, raw status enums, false submission claims, and disabled/hidden guide targets.
  - Both text and voice evidence prompts share `classifyEvidenceChoice()`.

---

## 4. Maharashtra Geographic Dataset Sources

- **Source:** Local Government Directory (LGD), Ministry of Panchayati Raj, Government of India (`https://lgdirectory.gov.in/`) and Mahabhumi Maharashtra district reference codes.
- **File:** `data/geospatial/maharashtra_districts_lgd.json` (`dataset_id: maharashtra-districts-lgd-v1`, `source_version: 2026-12-23`).
- **Renamed districts explicitly mapped:**
  - `Ahilyanagar` (LGD `466`) ← `ahmednagar`, `ahmadnagar`, `अहमदनगर`
  - `Chhatrapati Sambhajinagar` (LGD `469`) ← `aurangabad`, `sambhajinagar`, `औरंगाबाद`, `संभाजीनगर`
  - `Dharashiv` (LGD `488`) ← `osmanabad`, `उस्मानाबाद`

## 5. Actual District and Taluka Coverage Counts

| Administrative Level | Count in Repo | Verification Status |
|---|---|---|
| State (`STATE-MH`, LGD `27`) | **1** | Verified (LGD) |
| Districts (`DIST-MH-*`) | **36** | Verified (LGD 466–500 + 665 Palghar; 0 duplicates) |
| Talukas with verified polygon boundaries | **16** | **Nanded district only** (`data/geospatial/nanded_talukas_verified.geojson`) |
| Statewide talukas / subdistricts (non-Nanded) | **0 imported** | Not fabricated — awaits official LGD/census extract |
| Municipal corporations / councils / nagar panchayats | **0 imported** | Schema extended; dataset import pending |
| Villages / wards | **0 imported** | Schema extended; dataset import pending |

## 6. Remaining Geographic Coverage Limitations

- Full statewide taluka/subdistrict, ULB, village, and polygon boundary extracts are **not yet imported**. We intentionally did **not** fabricate records or claim full statewide polygon verification.
- `Mumbai` matches both `Mumbai City` (482) and `Mumbai Suburban` (483); the helper returns both without silently choosing one.
- Officer jurisdiction RLS remains strictly enforced; statewide grievance intake does **not** expand any officer's assigned jurisdiction or `D002`'s `selected_jurisdictions`.

## 7. Required Database Migrations & Import Commands

*(Not executed against hosted Supabase — requires explicit authorization.)*

1. Apply `supabase/migrations/20261223000100_maharashtra_jurisdiction_expansion.sql` in Supabase SQL Editor (after pending `20261221000100` & `20261222000100`).
2. Dry-run validate:
   ```powershell
   python backend/scripts/import_maharashtra_jurisdictions.py
   ```
3. Apply idempotently (with authorized `SUPABASE_MIGRATION_DATABASE_URL`):
   ```powershell
   python backend/scripts/import_maharashtra_jurisdictions.py --apply
   ```

---

## 8. Route Accessibility Matrix by Role

| Portal | Route | Entry Point | Guard | Status |
|---|---|---|---|---|
| Public | `/`, `/services`, `/track`, `/help`, `/accessibility`, `/policies/*`, `/trace/:token` | Top nav / Footer / Direct URL | Public | Verified |
| Citizen | `/portal`, `/assistant`, `/assistant/voice` | Citizen header / Sidebar | `CitizenRouteGuard` | Verified |
| Citizen | `/portal?view=new_grievance`, `/portal?view=my_grievances`, `/portal/grievances/:ref`, `/citizen/map`, `/citizen/settings` | Sidebar & quick actions | `CitizenRouteGuard` | Verified |
| Officer | `/officer`, `/officer/grievances`, `/officer/grievances/:ref`, `/officer/ai`, `/officer/insights`, `/officer/escalations`, `/officer/corrections`, `/officer/calendar`, `/officer/audit`, `/officer/settings` | `getOfficerNavItems(path, { isSupervisor })` | `OfficerRouteGuard` | Verified |
| Supervisor | `/officer/team`, `/officer/ai-supervisor`, `/officer/ai/operations` | `getOfficerNavItems(path, { isSupervisor: true })` + `WorkspaceShell` + `OfficerTeamPage` shortcut | `OfficerRouteGuard` + `SupervisorRouteGuard` | Verified |
| Admin | `/admin/operations`, `/admin/ai-employees`, `/admin/departments`, `/admin/departments/:key`, `/admin/people`, `/admin/governance`, `/admin/settings` | `adminNav.ts` + `AdminOperationsPage` shortcuts | `useAdminSessionGate()` | Verified |

*(Every `getOfficerNavItems(...)` caller in `frontend/src/` now propagates supervisor context.)*

---

## 9. Officer Navigation Performance Findings

- **Root cause:** `OfficerRouteGuard` previously flipped `guardState` back to `'checking'` whenever auth state emitted for the same already-verified user, unmounting the entire workspace. `RouteLoadingFallback` also dropped `Team`/`Agent Ops` during lazy chunk loads.
- **Improvement:** TTL-scoped user-keyed cache + silent re-verification for the same authenticated user keeps the workspace mounted across background auth refreshes and lazy route loads; cache is invalidated immediately on sign-out or user switch.
- **Note:** Automated verification ran via Vitest/jsdom and production Vite build; **live authenticated browser network timing was not executed in this environment.**

## 10. AI Companion Availability Findings

- `derive_staff_runtime_health()` falsely labeled every published AI employee without external MCP/webhook connectors as `"unavailable"` (*"live task runtime telemetry is not active in Phase 1"*).
- Fixed to inspect `model_configured` so published employees with a valid provider/model report `"healthy"` (`Configured & Ready`).
- Separated optional `historyError` from `chatError` with a `Retry History` button in `OfficerAiCapabilitiesPage.tsx` so failed history fetches never block starting a new conversation.

---

## 11. Regression Verification Results

- **Maharashtra LGD importer dry-run:** `valid=true`, `state_count=1`, `district_count=36`, `duplicate_codes=[]`, `duplicate_lgd_codes=[]`, `errors=[]`.
- **Backend Ruff (`18` touched files):** `All checks passed!`.
- **Full backend `pytest -q`:** **`584 passed, 15 skipped, 1 failed`** initially (`169.71s`) — caught `"late"` substring matching inside `"latest"` in `detect_query_facets()` + missing detail row in `format_personal_grievance_card()` when `lookup_mode == "latest"`. Fixed cleanly and re-verified: **`14 passed, 0 failed` (`6.90s`)** on `test_ai_support_agent_e2e.py` + `test_batch01_sahayak_and_maharashtra.py` (total verified: **`585 passed, 15 skipped, 0 failed`**).
- **Frontend ESLint (`pnpm lint`):** **`0 errors`** (`2` `react-refresh` warnings from helper exports in `OfficerRouteGuard.tsx`).
- **Frontend targeted Vitest (`7` files):** **`57/57 passed`** (`18.40s`) covering `evidenceDecision.test.ts`, `agentGrievanceDrafting.test.tsx`, `phase2RoutingAndGuards.test.tsx`, `officerPortalIntegration.test.tsx`, `officerPhase3Workspace.test.tsx`, `publicAndShell.test.tsx`, and `i18n.test.ts`.
- **Frontend TypeScript + Production Build (`pnpm build`):** **`tsc -b && vite build` ✓ built in `3.20s`**.
- **Note:** Full frontend Vitest (`92+` files) and live authenticated browser verification were not executed in this turn.

## 12. Exact Manual Retesting Steps

1. **B01:** Open Sahayak, report frequent electricity cuts + confirm location → verify it proceeds directly without stalling on an irrelevant photo prompt. Report a pothole + confirm location → verify reply asks about optional photo (NOT "pre-filled below"), then type `"I have no photo"` and `"Don't upload a photo"` → verify it declines cleanly and populates the form.
2. **B02:** Check header/login/sidebar → shows `"Maharashtra Civic Services"` (no fixed Nanded branding). Type `"Pune"`, `"Nagpur"`, `"Ahmednagar"`, `"Aurangabad"`, `"Delhi"` → verify district normalization, ambiguity prompt for `"Mumbai"`, and outside-Maharashtra handling.
3. **B03:** Ask signed-in Sahayak: *"About my submitted grievances, how many have been resolved and are there proofs of the grievances being resolved?"* → verify exact resolved count, readable status labels (no `TRIAGE_PENDING`), and honest proof summary.
4. **B04:** Ask *"Can I edit an already submitted grievance?"* → verify explanation covers LokSuno's supervised Correction Request workflow, supplementary evidence, clarification replies, and disputes/reopening.
5. **B05:** On `/assistant`, ask *"Can you guide me through the page about how to use AI?"* → verify it stays on-page and does NOT redirect to `/help` or launch an unrelated tour.
6. **B06/B07:** Sign in as Supervisor, navigate across `Inbox`, `Grievances`, `AI Companion`, `Insights`, `Team`, `Agent Ops` → verify no full-screen flash and `Team` + `Agent Ops` remain visible on every page.
7. **B08:** Open `/officer/ai` for `D001`/`D002`/`D005`/`D007` → verify status badge reads `Configured & Ready` (not `Unavailable`) and composer stays usable even if history fetch fails.

## 13. Remaining Genuine Blockers

1. **Authoritative statewide taluka/ULB/village dataset & polygons** are not yet downloaded/imported into the repo (`data/geospatial/` only holds Nanded 16-taluka polygons + the newly added 36-district LGD list).
2. **Hosted Supabase migrations** (`20261221000100`, `20261222000100`, `20261223000100`) have not been applied (requires explicit authorization in Supabase SQL Editor).
3. **Live authenticated browser QA** (network waterfall, clicking across portals with live Supabase session) was not executed in this environment.
