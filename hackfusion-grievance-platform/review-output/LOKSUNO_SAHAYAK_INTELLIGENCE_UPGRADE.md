# LokSuno — Sahayak Conversational Intelligence & Location Architecture Upgrade

**Branch:** `integration-loksuno-ai` (fast-forwarded from `a362d77` to `870120a` before edits; **not pushed**)
**Local Commits:**
- `665a1c0` — `feat(sahayak): add multi-intent decomposition, isolated multi-draft state, and location provenance decision`
- `e27a621` — `feat(sahayak-ui): add active draft switcher, stale-response guards, and bounded GPS refinement`
- `24f69b2` — `test(sahayak): add adaptive behavioral evaluation framework covering scenario families A-AJ`

---

## 1. Root Causes Discovered

1. **Single-intent-per-turn assumptions & early returns (`orchestrator.py`, `provider.py`, `langgraph_agent.py`):**
   - `SupportLLMResponse` carried only one scalar `intent: str` with no structured multi-intent decomposition.
   - `CitizenSupportOrchestrator._compose_reply()` returned early on the first `denied` (`AUTH_REQUIRED`) or `unavailable` tool summary, discarding valid co-requested intents (e.g., personal counts + proof + starting a new grievance, or shopping request + water grievance).
   - Tool execution authorized tools only against the single primary `intent_id` rather than any legitimate intent in a multi-intent turn.
2. **Single shared draft state per conversation (`schemas.py`, `memory.py`, `langgraph_agent.py`):**
   - `ConversationState` held only one flat `draft_state` with no stable `draft_id`, no `version`, no `drafts` map, and no `draft_order`.
   - Starting a second unrelated grievance in the same chat could overwrite or inherit fields (`locality`, `taluka_name`, `category`, `attachments`) from the first draft.
   - Attachments (`SessionAttachmentSummary`) were not bound to a `draft_id`.
3. **No optimistic concurrency or stale-response/late-GPS fencing (`langgraph_agent.py`, `CitizenSupportCompanion.tsx`, `useBrowserGeolocation.ts`):**
   - Delayed model responses or GPS callbacks had no `target_draft_id`, `expected_draft_version`, or epoch counter preventing mutation of a newly switched draft.
4. **Coarse single-shot geolocation (`useBrowserGeolocation.ts`):**
   - Acquired only one `getCurrentPosition()` reading without bounded refinement when initial accuracy was coarse (`> 35 m`).
5. **Validator gaps (`response_validation.py`, `provider.py`):**
   - No deterministic multi-intent coverage report checking unhandled intents, active draft identity, location source validity, or re-asked known fields.
   - `_coerce_intents()` initially skipped `RequestIntentItem` model instances when passed directly from Python callers (fixed and verified).
   - Unconfirmed saved-location leakage into `next_draft_state.locality` when `blocked_for_unconfirmed_location` fired (fixed via `clear_loc = clear_implausible_loc or blocked_for_unconfirmed_location` and verified by `test_unconfirmed_saved_location_blocks_ready_to_prefill_and_is_not_copied`).

---

## 2. Previous vs. Revised LangGraph Flow

### Previous
```mermaid
flowchart TD
    A["Citizen Message"] --> B["safety_gate"]
    B -->|"Safe"| C["prepare_context (single draft_state)"]
    C --> D["agent_model (single intent)"]
    D --> E["execute_tools (sequential, single intent auth)"]
    E --> F["compose_and_guide"]
    F --> G["commit_turn (single draft overwrite)"]
```

### Revised
```mermaid
flowchart TD
    A["Citizen Message + request_id + target_draft_id + expected_draft_version"] --> B["safety_gate (112 emergency / injection)"]
    B -->|"Emergency / Injection"| H["commit_turn (atomic multi-draft save)"]
    B -->|"Safe"| C["prepare_context (active draft + compact summaries of suspended drafts)"]
    C --> D["agent_model (structured multi-intent + task_transition + LLM draft)"]
    D -->|"Provider error"| Z["END (honest error envelope)"]
    D -->|"Proposed tools"| E["execute_tools (multi-intent auth + parallel read-only batch)"]
    D -->|"No tools"| F["compose_and_guide"]
    E --> F
    F --> F1["Optimistic Version / Stale Guard"]
    F1 --> F2["Multi-Draft Transition Engine (new / switch / suspend / cancel / explicit loc reuse)"]
    F2 --> F3["Per-Draft Attachment Binding + Location Provenance Gate"]
    F3 --> F4["Catalog Grounding + Whole-Draft Coherence & Semantic Category Evaluator"]
    F4 --> F5["Multi-Part Reply Composer (no early-return dropping)"]
    F5 --> F6["Coverage & Consistency Validator"]
    F6 --> H
    H --> Y["END (SupportMessageResponse + draft_summaries + coverage_report)"]
```

---

## 3. Conversation vs. Draft State Ownership

- **Conversation-level (`ConversationState`):** `preferred_language`, `active_intent`, `active_task`, `guidance_state`, `active_draft_id`, `drafts`, `draft_order`, `last_turn_request_id`, `last_turn_intents`.
- **Grievance-specific (`GrievanceDraftProgressState`):** `draft_id`, `version`, `label`, `lifecycle_stage` (12 states including `suspended`, `submitted`, `cancelled`, `awaiting_submission_confirmation`, `retryable_failure`), `category_id`, `category_name`, `subcategory`, `department_name`, `district_name`, `jurisdiction_id`, `taluka_name`, `locality`, `latitude`, `longitude`, `accuracy_metres`, `location_captured_at`, `location_source`, `location_confirmed`, `incident_date`, `incident_duration`, `reference_number`, `desired_outcome`, `sensitive`, `identity_hiding`, `evidence_status`, `attachment_ids`, `submission_ref`.
- **Isolation guarantee:** Starting a `new_draft` suspends the previous draft intact and creates a fresh `drf_...` draft with zero inherited category, location, coordinates, or attachments. Cross-draft location reuse occurs **only** when `reuse_location_from_draft_id` is explicitly populated.
- **Backward compatibility:** `ConversationState.draft_state` stays synced with `drafts[active_draft_id]`.

---

## 4. Location Selection & Provenance Flow (`evaluate_location_decision`)

1. **Explicit incident location** (`current_turn_text`): Always takes precedence over device GPS; checks Maharashtra district/subdistrict disambiguation (e.g., `Khed` returns `ambiguous_subdistrict_across_districts` unless district narrows it) and flags locations outside Maharashtra.
2. **Confirmed live browser GPS** (`live_gps_confirmed`): `useBrowserGeolocation.ts` runs `getCurrentPosition()` first (instant fix); only if accuracy exceeds `35 m` does it start a bounded `watchPosition()` refinement (max `3` readings, max `10 s`, stopped immediately on accuracy target, cancellation, draft switch, or unmount). Never continuously tracks citizens. Checks Maharashtra EPSG:4326 bounding envelope and `250 m` accuracy confirmation threshold.
3. **Explicitly confirmed saved suggestion** (`user_confirmed_suggestion`): Used only when the citizen explicitly picks or confirms a saved address.
4. **Unset** (`unset`): Never silently selects saved home addresses or defaults to Nanded. Offline coordinates without reverse-geocoded addresses are preserved with `needs_confirmation = true`.

---

## 5. Maharashtra Geographical Coverage (Verified Counts)

Validated live via `app.db.geospatial.maharashtra_geography.validate_maharashtra_hierarchy()` against `data/geospatial/`:
- **Districts:** `36`
- **Subdistricts / Talukas:** `355` across `34` districts (`482` Mumbai City and `483` Mumbai Suburban are urban districts with `0` rural talukas, served by BMC)
- **Urban Local Bodies (ULBs):** `406` (`27` `MUNICIPAL_CORPORATION`, `248` `MUNICIPAL_COUNCIL`, `131` `NAGAR_PANCHAYAT`)
- **Orphan subdistricts / ULBs:** `0` / `0`
- **Duplicate subdistrict names requiring district disambiguation (`7`):** `akola`, `ashti`, `kalamb`, `karanja`, `karjat`, `khed`, `malegaon`
- **Polygon boundaries on disk:** `16` verified Nanded taluka polygons (`nanded_talukas_verified.geojson`). Other districts do **not** yet have local polygon boundary files — coordinate-only resolution outside Nanded reports honest envelope screening and asks for confirmation rather than fabricating boundaries.

---

## 6. Automated Verification Results (Actual Runs)

| Check | Result |
|---|---|
| Backend Ruff (`app/features/ai_support/`, `app/db/geospatial/`, `tests/ai_support/eval/`, modified tests) | **All checks passed!** |
| Backend Full `pytest -q` (final clean run after last edit) | **`612 passed, 15 skipped, 0 failed`** (`264.66s`) |
| Adaptive eval framework (`tests/ai_support/eval/`) | Included in full `612 passed` run (offline deterministic; `RUN_LIVE_EVAL=1` disabled by default) |
| Frontend ESLint (all touched files) | **0 errors, 0 warnings** |
| Frontend Production Build (`tsc -b && vite build`) | **`✓ built in 6.05s`** (`374` modules) |
| Frontend Full `vitest run --pool=forks` (initial full run) | **`92/95 files passed (344/347 tests)`** |
| Targeted frontend reruns after fixes (`locationPicker.test.tsx`, `handoffRegressions.test.tsx`) | **`7/7` and `6/6` passed** |
| Unrelated pre-existing failure (`officerWorkQueue.test.tsx:311`) | Still fails standalone (`1 failed, 3 passed`); zero `officer-portal/` files were modified in this upgrade |
| Hygiene check for word `demo` in new code/UI | **0 matches** |

---

## 7. Implementation Status Breakdown

### Implemented and Verified (Automated Offline)
- Multi-intent structured schema (`RequestIntentItem`) with coercion & per-intent auth.
- Multi-draft isolation (`draft_id`, `version`, `drafts`, `draft_order`, `GrievanceDraftSummary`).
- Task transitions (`new_draft`, `switch_draft`, `suspend_current`, `cancel_current`, `correct_active`, explicit `reuse_location_from_draft_id`).
- Optimistic concurrency / stale-response fencing (`target_draft_id`, `expected_draft_version`, frontend `draftEpochRef`).
- Per-draft attachment binding (`SessionAttachmentSummary.draft_id`).
- Parallel execution of independent read-only tools via `asyncio.gather`.
- Multi-part reply composition without early-return intent dropping (`orchestrator.py`).
- Coverage & consistency report (`evaluate_turn_coverage_and_consistency`).
- `evaluate_location_decision()` + `validate_maharashtra_hierarchy()` + bounded GPS refinement (`useBrowserGeolocation.ts`).
- Compact `ActiveDraftSwitcherBar` UI component (shown only when active/saved drafts exist; neutral 4px styling).
- Adaptive behavioral evaluation framework & tests covering scenario families A–AJ (`backend/tests/ai_support/eval/`).
- Turn profiling telemetry (`support.turn.profile`: `elapsed_ms`, `tool_count`, `intent_count`, `draft_count`, `stale_ignored`).

### Implemented, Awaiting Live Browser / LLM Verification
- End-to-end live Gemini multi-intent & multi-draft conversations (paid LLM calls were intentionally **not** run automatically).
- Real device browser geolocation accuracy refinement under moving/indoor GPS conditions.

### Remaining Limitations / Not Implemented
- Polygon boundaries exist only for Nanded's `16` talukas; remaining `35` districts rely on LGD name/district/ULB hierarchy matching plus envelope checks rather than point-in-polygon adjudication.
- `officerWorkQueue.test.tsx:311` (`Loading requested grievance case` banner assertion) is a pre-existing failure outside this upgrade's scope.
- No hosted database migration was created or applied; new `ConversationState` fields persist cleanly inside the existing `app.support_sessions.conversation_state` JSONB column with full backward compatibility.

---

## 8. Performance & Model-Call Impact

- Simple single-turn questions continue to use **1 primary LLM call** (no extra planning/decomposition LLM call added).
- Independent read-only tools now run **concurrently** via `asyncio.gather`.
- Coverage checking (`evaluate_turn_coverage_and_consistency`) and multi-draft state transitions run deterministically in Python (**0 extra LLM calls**).
- Whole-draft coherence & semantic category evaluation runs **only** when finalizing a `ready_to_prefill` draft.
- `CONVERSATION DRAFTS` prompt block sends compact non-PII summaries (ID, label, stage, department, taluka, active flag) rather than duplicating full descriptions/attachments from suspended drafts.

---

## 9. Manual Testing Instructions

1. Start backend & frontend locally on `integration-loksuno-ai`.
2. **Multi-intent + unsupported request:** Send *"Order two headphones and draft a grievance about irregular tap water supply."* Confirm headphones are politely declined while the water draft starts cleanly.
3. **Multi-draft isolation:** Start an electricity grievance in Nagpur, click **Start another** (or say *"Now report garbage accumulation in Pune"*), confirm the Nagpur draft shows under **Other drafts** as **Saved**, and the Pune draft does not inherit Nagpur or electricity attachments.
4. **Draft switching & explicit location reuse:** Click **Continue ...** for the Nagpur draft to verify restoration; then start another grievance and explicitly ask to reuse the previous complaint's location.
5. **Bounded GPS:** Click **Use current location** on a draft missing location; verify consent prompt, accuracy-aware capture, and clear fallback choices if denied.
6. **Optional live eval:** Only if you explicitly authorize paid API usage, set `RUN_LIVE_EVAL=1` when running live evaluation harnesses.
