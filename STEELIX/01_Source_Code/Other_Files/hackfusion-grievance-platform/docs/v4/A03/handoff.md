# LokSuno v4 Ticket A03 Handoff — Investigation and Ownership

## 1. Assignment & Branch Context
- **Owner:** Developer A (`Jaykrishna`)
- **Ticket:** `A03` — Investigation and ownership (`Phase 2 / CP01–CP05 / G01, G03, G14`)
- **Branch:** `jk-verified` (following A02 commit `13520c9`)
- **Additive Migration:** `supabase/migrations/20261226000200_v4_a03_investigation_and_ownership.sql` (strictly ordered after `20261226000100_v4_a02_durable_workflow_runtime.sql`; not applied to hosted Supabase)

## 2. Modules & Adapters Published
- **`backend/app/features/v4_investigation/`**:
  - `_contracts_bridge.py`: safe path resolver for `contracts.v4` (`C1EventEnvelope`, `C2CaseTaskPacket`, `C2RequiredTaskSpec`, `C3ProofAssessmentPacket`, `RiskLevel`, `VirtualClock`).
  - `schemas.py`: `InvestigationIntakeInput`, `InvestigationResult`, `ServiceZoneRecord`, `PermittedGeoResolution`, `BranchReadResult`, `ContradictionRecord`, `UnknownRecord`, `CivicImpactCandidate`, `DelayRiskAssessment`.
  - `privacy.py`: `extract_mixed_language_signals` (EN/HI/MR & transliterated cues) and `sanitize_external_investigation_query` reusing `public_info.privacy_query_builder` (`scrub_text_for_public_query`, `_BOUNDARY_FORBIDDEN_RE`) + `sanitize_safe_summary`.
  - `location.py`: `resolve_permitted_location` enforcing permitted coordinates, GPS accuracy threshold checks (refusing silent GPS assumptions), landmark/asset/jurisdiction matching, and ambiguous-owner clarification prompts.
  - `fanout.py`: `execute_bounded_fanout` across `evidence`, `historical_outcomes`, `sops`, `local_advisories`, `related_incidents`, and `ownership` with bounded concurrency, timeouts (`TIMED_OUT`), stale advisory checks (`STALE`), conflict surfacing (`CONFLICT`), and latency/cost accounting.
  - `service.py`: `InvestigationOrchestrator` (idempotent by `(case_id, epoch, idempotency_key)`), urgency/sensitive/identity-hiding pre-enrichment gate, severity-weighted risk evaluation, candidate-only `civic_impact` evaluation (`evaluated_as_candidate_only=True, promoted=False`), SLA + historical duration delay forecasting (`schedule_only_restoration_inferred=False`), canonical `C2CaseTaskPacket` emission, and `register_a03_v4_handler`.
- **`backend/app/features/department_ai/v4_investigation_adapter.py`**:
  - `build_intake_from_classification`, `build_default_history_reader`, and `investigate_classified_grievance` bridging `ClassificationCatalogue` and `historical_case_retrieval` into `InvestigationOrchestrator` while preserving Category Master routing authority and intake idempotency.

## 3. Verified Results
- `ruff format --check` & `ruff check` on `app/features/v4_investigation`, `app/features/department_ai/v4_investigation_adapter.py`, `tests/v4/A03`: **10 files formatted, 0 errors**.
- `pytest tests/v4/ tests/test_g1_contract_compatibility.py tests/test_department_ai_phase3_classification.py tests/test_d1_stage4_proactive.py tests/public_info/ -v`: **50 passed, 0 failed**.
- Coverage proven in `backend/tests/v4/A03/test_a03_investigation_and_ownership.py`:
  1. Mixed-language (`Marathi + Hinglish + English`) critical hazard detection with PII scrubbed from outward queries and intake idempotency preserved.
  2. Sensitive / identity-hiding pre-enrichment gate blocking external queries (`REDACTED_SKIPPED`) and routing immediately to `IMMEDIATE_HUMAN_QUEUE`.
  3. Conflicting ownership records surfaced as `ContradictionRecord(code="CONFLICTING_OWNER_RECORDS")` -> `NEEDS_CLARIFICATION`.
  4. Missing location and low-accuracy GPS refusing silent GPS assumptions (`assumed_gps_avoided=True`, clarifying context prompt).
  5. Bounded provider timeout (`TIMED_OUT` + `PROVIDER_TIMEOUT`) and stale notice (`STALE` + `STALE_NOTICE`) joining explicitly without silent empty success, plus explicit rejection of schedule-only restoration inference.
  6. Severity-and-impact risk ranking (`CRITICAL` single hazard outranking 50 minor complaints) and candidate-only `civic_impact` tag (`promoted=False`).
  7. End-to-end composition with Category Master classification adapter, `C3ProofAssessmentPacket`, and A02 `DurableWorkflowRunner`.
