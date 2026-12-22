# LokSuno G1 Shared Interface Contract — v1 (`contract v1`)

- **Contract Version:** `1.0.0` (`contract v1`)
- **Base Branch / Commit:** `redesign` @ `4a7d1e0ba4644c168a19b4b3f767607bda37a28b`
- **Publisher / Single Writer:** D1 (Om — AI and integration lead)
- **Publication Status:** `PUBLISHED_SINGLE_SOURCE` (validated against existing Python/TS types; **no routine D2/D3 approval round required**)
- **Team Approval Claimed:** `false` (D2 and D3 consume identical read-only copies and build independently; raise only genuine breaking mismatches)

> Follow the single-publisher rule: D1 owns `contracts/`. D2 and D3 read identical copies and build against `contract v1` using isolated tests. If a breaking field change is genuinely unavoidable, isolate it and send D1 the exact mismatch plus failing example.

---

## Universal Checks (All 6 Boundaries)

1. Resolve actor strictly from authenticated request context or authorized worker context (`actor_user_id`). Never trust client-supplied role/scope overrides.
2. Recheck authorization scope, canonical status, and `expected_case_version` / `grievance_version` inside the write transaction.
3. Replaying the same `idempotency_key` / `execution_idempotency_key` returns the prior result (no duplicate effects).
4. Reject conflicting reuse of an idempotency key with HTTP `409 Conflict`.
5. Reload authoritative case state on stale version conflict (`409`).
6. Distinguish transient provider outages (`503` / `PROVIDER_UNAVAILABLE`, `retryable: true`) from policy denials (`403` / `POLICY_RESTRICTED`, `retryable: false`).

---

## B1 — D2 → D1: Confirmed Intake & Classification Job

**Code source:** `app.features.department_ai.classification_schemas.GrievanceClassificationInput`, `app.jobs.workflow_worker.PostgresWorkflowWorker`

**Required fields:**
- `grievance_id` (`uuid`), `tracking_ref` (`str`), `grievance_version` (`int`, default `1`)
- `title` (`str`), `description` (`str`)
- `submitted_category_id` (`str | None`), `submitted_department_id` (`uuid | None`), `submitted_jurisdiction_id` (`uuid | None`)
- `broad_taluka` (`str | None`), `broad_locality` (`str | None`)
- `is_sensitive` (`bool`), `identity_hiding` (`bool`), `preferred_language` (`"en" | "hi" | "mr"`)
- Companion job envelope fields: `job_type` (`"classify_and_route_grievance"`), `idempotency_key` (`classify:<grievance_id>:v1`), `evidence_ref_ids` (opaque UUIDs only — never raw storage paths)

**Success example (`GrievanceClassificationInput` + job metadata):**
```json
{
  "job_type": "classify_and_route_grievance",
  "grievance_id": "00000000-0000-4000-8000-000000000101",
  "tracking_ref": "LS-2026-DEMO0001",
  "grievance_version": 1,
  "title": "No water supply in Ward 4",
  "description": "Piped water supply stopped near the main tank since morning.",
  "broad_taluka": "Nanded",
  "broad_locality": "Ward 4",
  "submitted_category_id": "water-supply",
  "submitted_department_id": null,
  "submitted_jurisdiction_id": null,
  "is_sensitive": false,
  "identity_hiding": false,
  "preferred_language": "mr",
  "evidence_ref_ids": ["00000000-0000-4000-8000-000000000201"],
  "idempotency_key": "classify:00000000-0000-4000-8000-000000000101:v1"
}
```

**Failure example (incomplete draft — must NOT enqueue job):**
```json
{
  "error_code": "MISSING_REQUIRED_FIELDS",
  "missing_details": ["location", "explicit_confirmation"],
  "ticket_created": false,
  "retryable": false
}
```

---

## B2 — D2 → D1: Incident / Duplicate Analysis

**Code source:** `app.features.ai_case.contracts.RelatedIncidentMatchType`, `app.features.department_ai.knowledge_and_incident_schemas`

**Allowed `match_type` enum values (exact):**
- `"same_citizen_duplicate"`
- `"multi_citizen_same_incident"`
- `"similar_different_location"`
- `"recurring_root_cause"`

**Safety invariant:** A suggestion can **never** silently merge tickets or hide individual citizen references (`auto_merge_permitted: false`).

**Success example:**
```json
{
  "source_grievance_id": "00000000-0000-4000-8000-000000000101",
  "candidates": [
    {
      "grievance_id": "00000000-0000-4000-8000-000000000102",
      "tracking_ref": "LS-2026-DEMO0002",
      "match_type": "multi_citizen_same_incident",
      "score": 0.84,
      "score_meaning": "combined_text_geo_time_similarity",
      "signals": ["text", "location", "time"],
      "evidence_limitations": "metadata_and_text_only_cnn_not_enabled"
    }
  ],
  "auto_merge_permitted": false
}
```

**Failure / no-match example:**
```json
{
  "source_grievance_id": "00000000-0000-4000-8000-000000000101",
  "candidates": [],
  "no_match_reason": "No open grievance within configured spatial/time window.",
  "evidence_limitations": "cnn_evaluator_disabled",
  "auto_merge_permitted": false
}
```

---

## B3 — D3 → D1: Policy & Staff Eligibility Decision

**Code source:** `app.features.department_ai.classification_schemas` (`ValidationOutcome`, `DispatchStatus`, `HumanReviewStatus`), `CONFIDENCE_REVIEW_THRESHOLD = 0.70`, `POLICY_VERSION = "CATEGORY_MASTER_V1"`

**Safety invariant:** Sensitive / identity-hiding cases, missing authority, or confidence `< 0.70` **always** set `requires_human_review: true` and `eligible_for_dispatch: false`. Never auto-reject or auto-close sensitive cases.

**Success example (eligible routine request):**
```json
{
  "eligible_for_dispatch": true,
  "permitted_action": "DISPATCHED_TO_EMPLOYEE",
  "validation_outcome": "VALIDATED",
  "responsible_department_id": "00000000-0000-4000-8000-000000000301",
  "target_jurisdiction_id": "00000000-0000-4000-8000-000000000401",
  "scoped_assignee_id": null,
  "policy_version": "CATEGORY_MASTER_V1",
  "policy_rule": "routine_water_supply_auto_dispatch",
  "requires_human_review": false,
  "review_reasons": []
}
```

**Denial / review example (sensitive case):**
```json
{
  "eligible_for_dispatch": false,
  "permitted_action": null,
  "validation_outcome": "POLICY_RESTRICTED",
  "policy_version": "CATEGORY_MASTER_V1",
  "policy_rule": "sensitive_case_human_review_required",
  "requires_human_review": true,
  "review_reasons": ["SENSITIVE_CASE_REQUIRES_HUMAN_REVIEW"]
}
```

---

## B4 — D1 → D3: Proposed Action Request & Approval Contract

**Code source:** `app.features.department_ai.action_policy_and_execution`, `app.features.department_ai.phase4_schemas` (`ApprovalActionType`, `ApprovalStatus`, `AiActionApprovalRecord`)

**Allowed `tool_name` values:** `status.propose`, `assignment.propose`, `copilot_draft_reply`, `verify_resolution`, `supervisor.delegate`

**Allowed `action_type` values:** `PROPOSE_STATUS_TRANSITION`, `PROPOSE_ASSIGNMENT`, `DRAFT_CITIZEN_REPLY`, `VERIFY_RESOLUTION`, `CROSS_DEPT_DELEGATION`, `SEND_DEPARTMENT_EMAIL`

**Safety invariant:** Only D3's transition/assignment service mutates operational grievance state.

**Success example:**
```json
{
  "grievance_id": "00000000-0000-4000-8000-000000000101",
  "expected_case_version": 2,
  "execution_idempotency_key": "approval:00000000-0000-4000-8000-000000000501:exec:v1",
  "tool_name": "status.propose",
  "action_type": "PROPOSE_STATUS_TRANSITION",
  "action_digest": "sha256:0000000000000000000000000000000000000000000000000000000000000000",
  "approval_id": "00000000-0000-4000-8000-000000000501",
  "run_id": "00000000-0000-4000-8000-000000000601",
  "status": "EXECUTED"
}
```

**Failure example (stale version conflict):**
```json
{
  "status": "FAILED",
  "error_code": "VERSION_CONFLICT",
  "http_status": 409,
  "retryable": false,
  "safe_detail": "Case version changed before action execution; reload and re-evaluate."
}
```

---

## B5 — D2 ↔ D3: Evidence & Dispute Review

**Safety invariant:** Never expose raw storage bucket paths. Citizens cannot directly reopen a grievance or view internal staff evidence.

**Success example:**
```json
{
  "evidence_id": "00000000-0000-4000-8000-000000000701",
  "authorized": true,
  "dispute_status": "PENDING_REVIEW",
  "review_reference": "REV-2026-0001",
  "limitations": null
}
```

**Failure example:**
```json
{
  "evidence_id": "00000000-0000-4000-8000-000000000701",
  "authorized": false,
  "error_code": "EVIDENCE_SCOPE_DENIED",
  "http_status": 403,
  "safe_detail": "Evidence is outside caller access scope."
}
```

---

## B6 — D1 → D2 & D3: Events, Trace & Embedded UI Fields

**Code source:** `TriageExecutionEventSummary`, `DepartmentWorkExecutionRecord`, `frontend/src/features/department-ai/types.ts`

**Allowed `visibility` values:** `"public"`, `"staff_restricted"`

**Safety invariant:** `safe_summary` must be redacted via `sanitize_safe_summary`. Never publish raw prompts, private notes, API keys, or citizen identities.

**Success example:**
```json
{
  "run_id": "00000000-0000-4000-8000-000000000601",
  "step": "knowledge_retrieve",
  "safe_summary": "Retrieved 2 department policy citations for water supply outage SLA.",
  "tool_result": {"citation_count": 2, "status": "ok"},
  "timestamp": "2026-12-21T18:00:00Z",
  "correlation_id": "00000000-0000-4000-8000-000000000801",
  "visibility": "public"
}
```

**Failure example:**
```json
{
  "run_id": "00000000-0000-4000-8000-000000000601",
  "step": "model_classify",
  "safe_summary": "Model provider rate limited (HTTP 429); retry scheduled.",
  "tool_result": {"error_code": "CLASSIFICATION_RATE_LIMITED", "retryable": true},
  "timestamp": "2026-12-21T18:00:05Z",
  "correlation_id": "00000000-0000-4000-8000-000000000801",
  "visibility": "staff_restricted"
}
```
