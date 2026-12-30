# Dev B Integration Handoff (`dev-b/unified-operations`)

> **Do not merge or apply migrations blindly.** Review exact commit hashes across Dev A, Dev B, and Dev C first, create a dedicated integration branch, and run the combined PostgreSQL/RLS + cross-portal acceptance flow before enabling live providers.

## 1. Branch & Commit Lineage

- **Worktree:** `D:\DEKSTOP_\PROJECT\Hackfusion_4_wt_dev_b\hackfusion-grievance-platform`
- **Branch:** `dev-b/unified-operations` (branched from verified `origin/master` **`feaa0b7`**)
- **Primary branches untouched:** `master` (`feaa0b7`), `ui-redesign` (`ca0afdf`), `feat/v4-b-sprint` (`d6f0ed7`), `integration-loksuno-ai` (`2b824a4`).
- **Commits since `feaa0b7` (prior to this final QA/handoff commit):**
  - `bf085f4` — `fix(whatsapp): fail closed on missing dept, placeholder UUIDs, and task-ID assignment inference`
  - `c30c1d7` — `fix(work-orders): record confirmation waiver without ACCEPTED and add ownership binding contract`
  - `f412b68` — `fix(contractor): defer voice fallback intents outside DB locks to shared CallPlannerStore`
  - `fdd21b0` — `fix(whatsapp): require explicit assignment/contact origin and add Phase 3 fence tests`
  - `e93ab8a` — `feat(dev-b-4a): wire pre-dispatch fences, waiver policy gate, and durable voice job`
  - `73d23a1` — `feat(dev-b-4b): add shared incident execution, safe fanout, and policy re-evaluation`
  - `c1b55f4` — `feat(dev-b-4c): add separated clocks, frozen roster, proof gates, and 3-role escalation`
  - `42b1518` — `test(dev-b-4d): add Phase 4 offline acceptance harness incl 100-job queue recovery`
  - `3a0e303` — `fix(dev-b-5a): remove waiver self-auth and tautologies; persist durable outbox voice job`
  - `95eace5` — `fix(dev-b-5b): harden Sahayak hands-free voice barge-in, bandpass docs, and turn guard`
  - `5be1573` — `fix(dev-b-6a): enforce authoritative dispatch gate and Sahayak autoplay recovery`
  - `0e04d1f` — `chore(dev-b): fix SLA/voice test fixtures and add merge handoff`
  - *(final frontend regression check commit created immediately after this update)*

## 2. Migrations & Dependency Changes

### Proposed Additive Migration (NOT Applied)
- `supabase/migrations_proposed/20261230_dev_b_unified_ownership_additive.sql`
  - Adds `incident_id`, `v4_task_id`, `policy_version`, `confirmation_waived`, and waiver metadata columns on `work_orders` / `contractor_assignments`, plus `dispatch_origin_kind` / `contractor_assignment_id` on `whatsapp_dispatches` and `uq_work_order_active_incident`.
  - Pre-existing companion proposal already in base: `supabase/migrations_proposed/20261229_voice_integration_additive.sql`.
- **Duplicate migration prefixes already present in `feaa0b7` (Dev A must reconcile before applying):**
  - `20261228000500`: `20261228000500_citizen_profile_onboarding_and_verification.sql`, `20261228000500_remove_supervisor_role.sql`
  - `20261228000600`: `20261228000600_officer_command_center_v2.sql`, `20261228000600_worker_system_audit_event_rpc.sql`

### Backend Lockfile Drift (`backend/requirements.lock` — NOT Modified)
- `backend/pyproject.toml:30` declares `"twilio>=9.0.0,<10.0.0"`.
- `backend/requirements.lock` already pins `httpx==0.29.0` (line 13) and `PyJWT==2.15.1` (line 27), but is **missing `twilio`** and its transitive dependencies.
- Versions verified in isolated Dev B `.venv` (Python 3.14.10):
  - `twilio==9.14.1`, `aiohttp==3.14.5`, `aiohttp-retry==2.9.1`, `requests==2.34.2`, `urllib3==2.8.1`, `certifi==2026.11.20`, `charset-normalizer==3.5.3`, `idna==3.20`, `frozenlist==1.8.0`, `multidict==7.3.0`, `propcache==0.5.4`, `yarl==1.25.1`, `attrs==26.1.0`, `aiosignal==1.4.0`.
- **Reproducible fix (during integration):** regenerate/append only `twilio` + missing transitives from a clean lock pass without churning unrelated pinned versions. Do not remove `twilio` from `pyproject.toml`.

### Frontend Dependencies
- Installed strictly inside Dev B worktree via `corepack pnpm install --frozen-lockfile --prefer-offline` (pnpm v10.33.0). Zero edits to `package.json` or `pnpm-lock.yaml`; shared `node_modules` untouched.

## 3. Exact Integration Responsibilities & Callsites

### Dev A — Schema, Authoritative Policy, Waiver Authority & Consent
1. Review and sequence `supabase/migrations_proposed/20261230_dev_b_unified_ownership_additive.sql`; reconcile duplicate `20261228000500` and `20261228000600` prefixes.
2. Provide authoritative active `policy_version` snapshot + server-side waiver authorization rule (currently `work_orders/service.py` `assign_work_order_contractor` intentionally returns `403 WAIVER_POLICY_UNAVAILABLE`).
3. Provide typed incident membership persistence and dedicated contractor/citizen **voice consent** persistence (WhatsApp opt-in and E.164 format are never treated as voice consent).
4. Connect all Group 3 / Group 4 / V4 communication callsites to the **fresh authoritative policy record** — never compare a caller-supplied `policy_version` against itself. Specifically wire the 4 `_send_whatsapp(` callsites in `backend/app/features/contractor_automation/service.py`:
   - line **295** — `_dispatch_citizen_stage_notifications` (def line 245)
   - line **874** — `create_contractor_assignment` (def line 599)
   - line **1561** — `reassign_contractor` (def line 1343)
   - line **2088** — `verify_completion_evidence` (def line 1866)
   All four currently fail closed with `MISSING_POLICY_VERSION` when callers omit `policy_version`.
5. Enforce server-controlled lab-only mode (`HACKFUSION_STRICT_PROFILE=true` and `WHATSAPP_SEND_ENABLED=false`) across every channel including outbound worker execution (not only enqueue).

### Dev B — Lifecycle Wiring & Duplicate-Dispatch Protection
1. Wire `backend/app/features/work_orders/incident_execution.py` (`bind_or_reuse_shared_intervention`, `plan_safe_group_fanout`, `reevaluate_open_case_for_policy`) into live V4 / Group 4 / Group 3 commands, ensuring one active physical intervention per confirmed shared defect and zero duplicate dispatch.
2. Wire `backend/app/features/v4_workspace/lifecycle_clocks_and_roster.py` (`evaluate_clock_alerts`, `evaluate_incident_verification_cycle`, `evaluate_proof_gate`, `build_sanitized_event_envelope`) into feedback/waits, separated clocks, proof gates, and 3-role escalation (`citizen | officer | admin`).
3. Complete typed assignment binding and compare against Dev A's fresh authoritative policy version inside the same transaction/worker execution boundary before enabling live providers.
4. Keep `sweep_confirmation_timeouts_and_calls` writing `policy_version: None` until Dev A's authoritative policy column/service exists.

### Dev C — Role-Scoped Observability & UI Projections
1. Consume real persisted incident records, communication receipts/errors (including `lab_mock` / `SKIPPED_SANDBOX_POLICY` / `MISSING_POLICY_VERSION` / `DESTINATION_PHONE_MISMATCH`), clock states, and escalation envelopes in Manager, 3D Digital Twin, and Live Office views.
2. Enforce authorized role-scoped projections (`citizen | officer | admin`; `supervisor` was removed by `20261228000500_remove_supervisor_role.sql`).
3. Never synthesize fake delivery, ETA, consent, or incident-group state in UI; keep zero duplicate workflows.

## 4. Verification Status Matrix

| Capability | Status | Evidence / Blocker |
|---|---|---|
| Pre-dispatch fences, server-controlled `lab_mock_only`, normalized E.164 destination check, `"unresolved"` rejection | **OFFLINE VERIFIED** | `test_dev_b_phase3_unified.py`, `test_dev_b_phase4_acceptance.py`, `test_meta_whatsapp_transport.py` |
| Durable `contractor_voice_fallback_intent` outbox + worker registration | **OFFLINE VERIFIED** (consent-blocked) | Registered in `app/jobs/workflow_worker.py`; blocks with `MISSING_POLICY_VERSION` and `voice_consent_active=False` |
| Confirmation waiver server gate (`403 WAIVER_POLICY_UNAVAILABLE`) | **SCHEMA OR CONTRACT BLOCKED** | Waiting on Dev A authoritative waiver policy rule |
| Real `policy_version` check against DB at enqueue & worker execution across all 4 `_send_whatsapp` callers | **SCHEMA OR CONTRACT BLOCKED** | Waiting on Dev A authoritative active policy snapshot |
| Dedicated contractor/citizen voice consent persistence | **SCHEMA OR CONTRACT BLOCKED** | Table absent; outbound voice intentionally stays blocked |
| `work_orders/incident_execution.py` (shared order, fanout, policy re-eval) | **SOURCE READY** | Offline unit/harness tested; not yet wired to live DB/worker adapters |
| `v4_workspace/lifecycle_clocks_and_roster.py` (clocks, frozen roster, proof gates, escalation) | **SOURCE READY** | Offline unit/harness tested; not yet wired to live DB/worker adapters |
| Sahayak hands-free voice (`voiceAgent.ts`, `voicePlayback.ts`, `CitizenSupportCompanion.tsx`) | **OFFLINE VERIFIED** | `voiceAgent.test.ts` (5/5), `voicePlayback.test.tsx` (8/8), `citizenSupportCompanion.test.tsx` (4/4) |
| Standalone `loksuno-voice` Python & browser-voice SDK controller | **OFFLINE VERIFIED** | `test_voice.py` (`39 passed`), `test_browser_voice.mjs` (`5 passed`) |
| SLA endpoint 12-column projection (`g.category_id`) & historical stats | **OFFLINE VERIFIED** | `test_o5_sla_engine.py` fixed fixture matches real SQL projection |
| Real PostgreSQL RLS/concurrency across two connections | **NOT LIVE-TESTED** | Pending integration branch + approved migrations |
| Live browser microphone/autoplay + Meta/Twilio/ElevenLabs audio | **NOT LIVE-TESTED** | Pending approved credentials and live test window |
| End-to-end grouped incident case (A + B + C across portals) | **NOT LIVE-TESTED** | Pending A/B/C integration branch |

## 5. Exact Final Local QA Results

- **Backend app init:** `APP_INIT_OK openapi_paths= 383` (isolated Dev B `.venv`, Python 3.14.10)
- **Backend full 17-file sweep:** **`141 passed, 1 warning`** in `21.36s` (`ruff check --ignore E501`: `All checks passed!`)
  - Files: `test_dev_b_phase3_unified.py`, `test_dev_b_phase4_acceptance.py`, `test_contractor_whatsapp_replies.py`, `test_group3_contractor_automation.py`, `test_group3_group4_integration.py`, `test_group3_registry.py`, `test_group4_work_orders.py`, `test_meta_whatsapp_cloud.py`, `test_meta_whatsapp_transport.py`, `test_o10_sla_escalation.py`, `test_o5_sla_engine.py`, `test_v4_reply_hardening.py`, `test_v4_reply_lifecycle.py`, `test_voice_bridge.py`, `test_whatsapp_hardening_regression.py`, `test_whatsapp_media_recovery.py`, `test_whatsapp_phone_verification.py`.
- **Standalone `loksuno-voice`:** **`39 passed, 1 warning`** (`test_voice.py`) + **`5 passed, 0 failed`** (`test_browser_voice.mjs`).
- **Frontend `tsc -b --noEmit`:** exit `0`.
- **Frontend `eslint` (touched files):** exit `0` (`0 errors`, `0 warnings` on the 3 files touched in this checkpoint).
- **Frontend `vite build`:** exit `0` (`dist/` built in `3.66s`).
- **Frontend Vitest (7 files, 41 tests):** **`7 passed (7)` — `41 passed (41)`**:
  - `voiceAgent.test.ts` (5/5), `voicePlayback.test.tsx` (8/8), `citizenSupportCompanion.test.tsx` (4/4), `supportResumeContract.test.tsx` (2/2), `workflowSeparationAndSubmit.test.tsx` (8/8), `supportReconciliation.test.tsx` (4/4), `agentGrievanceDrafting.test.tsx` (10/10).
  - Real bug fixed: `CitizenSupportCompanion.tsx` `triggerDraftWorkflowFromButton` previously treated unfinalized seeds (missing `ready_to_prefill: true`) as ready drafts and bypassed `buildFlowFromBackendDraft`, dropping Section 3 optional fields (`incidentDate`, `incidentDuration`, `referenceNumber`, `desiredOutcome`), `sessionAttachableFilesRef`, and catalogs. It now gates direct reopen strictly on `ready_to_prefill === true` and reuses `buildFlowFromBackendDraft(seedDraft, null)` without invoking GPS or the LLM.
  - Selector/mock alignment to actual `feaa0b7` UI flows (zero tests deleted, skipped, or weakened): `Continue to Review (1)`, `No, continue without file`, `Edit grievance`, inline `Use Live Location` (disambiguated from toolbar icon), `+ New`, duration/evidence prompts, `location_source: 'live_gps_confirmed'`, and `SubmissionProgressCard` completion wait.
  - Backend and standalone `loksuno-voice` were untouched in this frontend-only checkpoint; prior verified `0e04d1f` results remain valid (`141 passed` backend 17-file sweep, `ruff` clean, `39 passed` Python + `5 passed` Node in `loksuno-voice`).

## 6. Integration Acceptance Criteria (For Combined Branch)

1. All migrations apply cleanly in order on a fresh/staging PostgreSQL instance with zero duplicate prefixes.
2. Live backend reads fresh authoritative `policy_version` and waiver authorization inside the DB transaction/worker — caller-supplied versions never self-authorize.
3. Missing voice consent blocks outbound voice calls; WhatsApp opt-in alone never authorizes voice.
4. Confirm two concurrent duplicate grievances for the same physical defect yield **one** active work order and zero duplicate contractor dispatches.
5. Verify real browser mic -> STT -> TTS -> autoplay unlock (or `speechSynthesis` fallback) -> **Stop speaking** -> resume listening across 3 turns with real backend audio.
6. Verify Manager / 3D / Live Office display real persisted receipt/error/clock/escalation events scoped strictly by role.
7. `backend/requirements.lock` includes pinned `twilio` + transitives reproducibly.
8. Zero secrets, `.env` files, or runtime SQLite/media artifacts committed.
