# B01 — C1–C7 Consumer Requirements & Compatibility Notes for Developer A

- **Against:** `contracts/v4` (`1.0.0`) @ `624cc44`
- **Status:** Compatible — no breaking schema edits requested. B modules consume A's `contracts/v4` directly.

## Port-by-Port Verification
1. **C1 (`C1EventEnvelope`):** B04/B05/B08 deduplicate by `event_id` and guard `epoch`/`revision` via `C1ConsumerGuard`. Additive request (optional): include `trigger_source` (`timer` | `inbound_event` | `manual`) in a future minor revision if needed for Explorer filtering.
2. **C2 (`C2CaseTaskPacket`):** B02/B03 consume `case_id`, `task_id`, `required_tasks`, `proof_requirements`, and reject stale `contract_version`.
3. **C3 (`C3ProofAssessmentPacket`):** B02/B03 produce full C3 packets including `rubric_version`, `model_version`, `prompt_version`, `limitations`, `contradictions`, and `authorized_for_consultation`. `C3EvidenceRef` supports `derivative_id` + `flagged_reuse`.
4. **C4 (`C4ConsultationCoverageSnapshot`):** B05/B06 emit immutable snapshots with `read_only_counters=True`, distinct denominator `eligible_cohort_count`, `coverage_ratio=None` when cohort is empty, and `unresolved_segments`.
5. **C5 (`C5DecisionPacket` / `C5ReviewDecisionReceipt`):** B07 validates via `verify_c5_review_against_packet` and returns exact `matching_digest` + `expires_at` + `blocker_codes`.
6. **C6 (`C6RecurrenceOrDisputeEvent`):** B08 emits `kind="recurrence_candidate"` strictly with `no_fanout_reopening=True`; official mutation remains exclusively in A09.
7. **C7 (`C7NotificationReceipt`):** B04 enforces `sent` vs `delivered` (`delivered_at` validator) and records `template_revision`, `channel`, `visibility`, and `error_class`.
