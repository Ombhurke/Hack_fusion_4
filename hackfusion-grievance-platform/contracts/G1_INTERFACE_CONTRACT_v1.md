# LokSuno G1 Shared Interface Contract — v1 (`contract v1`)

- **Contract Version:** `1.0.0` (`contract v1`)
- **Base Branch / Commit:** `redesign` @ `4a7d1e0ba4644c168a19b4b3f767607bda37a28b`
- **Owner / Single Writer:** D1 (Om — AI and integration lead)
- **Status:**
  - **D1 (Om):** `PROPOSED` (published on `feat/ai-lead`)
  - **D2 (Citizen Intake & Evidence):** `PENDING_REVIEW` — boundaries 1, 2, 5
  - **D3 (Safe Operations & Oversight):** `PENDING_REVIEW` — boundaries 3, 4, 5

> Reuse existing LokSuno names and types. Never change another module's inputs/outputs, shared job payloads, or paired API clients until affected owners explicitly accept this version.

---

## Universal Checks (All 6 Boundaries)

1. Resolve actor strictly from authenticated request context or authorized worker context (`actor_user_id`). Never trust client-supplied role/scope overrides.
2. Recheck authorization scope, canonical status, and `expected_version` / `expected_case_version` inside the write transaction.
3. Replaying the same `idempotency_key` / operation ID returns the prior result (no duplicate effects).
4. Reject conflicting reuse of an `idempotency_key` with HTTP `409 Conflict`.
5. Reload authoritative case state on stale version conflict (`409`).
6. Distinguish transient provider outages (`503` / `PROVIDER_UNAVAILABLE`, retryable) from policy denials (`403` / `POLICY_RESTRICTED`, non-retryable).

---

## Boundary 1 — D2 → D1: Confirmed Intake & Classification Job

**Existing code:** `app.jobs.workflow_worker.PostgresWorkflowWorker`, `app.features.department_ai.classification_schemas.GrievanceClassificationInput`

**Minimum agreed fields:**
- `grievance_id` (`uuid`), `tracking_ref` (`str`, e.g., `LS-2026-...`), `grievance_version` (`int`)
- `submitted_category_id` (`str`), `preferred_language` (`"en" | "hi" | "mr"`)
- `broad_taluka` (`str | None`), `broad_locality` (`str | None`), location provenance / precision
- `is_sensitive` (`bool`), `identity_hiding` (`bool`)
- Secure evidence reference IDs only (never raw storage paths or signed URLs)
- `idempotency_key` (`str`, e.g., `classify:<grievance_id>:v1`) — one submission schedules classification once

**Success example:**
```json
{
  "job_type": "classify_and_route_grievance",
  "grievance_id": "00000000-0000-4000-8000-000000000101",
  "tracking_ref": "LS-2026-DEMO0001",
  "submitted_category_id": "water-supply",
  "preferred_language": "mr",
  "location_precision": "exact_pin",
  "urgency_hint": "HIGH",
  "evidence_ref_ids": ["00000000-0000-4000-8000-000000000201"],
  "idempotency_key": "classify:00000000-0000-4000-8000-000000000101:v1",
  "is_sensitive": false,
  "identity_hiding": false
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

## Boundary 2 — D2 → D1: Incident / Duplicate Analysis

**Existing code:** `app.features.department_ai.knowledge_and_incident_schemas`, `incident_service.py` (D2-owned), `cnn_image_evaluator.py` (D2-owned)

**Minimum agreed fields:**
- `candidates[]`: `grievance_id`, `tracking_ref`, `match_type` (`RelatedIncidentMatchType`), `signals[]` (`text`, `location`, `time`, `visual`), `score` (`0.0–1.0` with stated meaning), `evidence_limitations` (`str | None`)
- `no_match`: explicit empty list with reason (never fabricated matches)
- **Safety invariant:** A suggestion can **never** silently merge tickets or hide individual citizen references.

**Success example:**
```json
{
  "source_grievance_id": "00000000-0000-4000-8000-000000000101",
  "candidates": [
    {
      "grievance_id": "00000000-0000-4000-8000-000000000102",
      "tracking_ref": "LS-2026-DEMO0002",
      "match_type": "likely_duplicate",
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
  "evidence_limitations": "cnn_evaluator_disabled"
}
```

---

## Boundary 3 — D3 → D1: Policy & Staff Eligibility Decision

**Existing code:** `app.features.department_ai.classification_schemas` (`ValidationOutcome`, `CatalogueCategoryEntry`), `app.features.status_transitions.schemas.ALLOWED_TRANSITIONS`

**Minimum agreed fields:**
- `eligible_for_dispatch` (`bool`)
- `permitted_action` (`str | None`)
- `responsible_department_id` (`uuid`), `target_jurisdiction_id` (`uuid | None`)
- `scoped_assignee_id` (`uuid | None`) or safe queue name
- `policy_version` (`str`, e.g., `CATEGORY_MASTER_V1`) & `policy_rule` (`str`)
- `requires_human_review` (`bool`), `review_reasons[]` (`str`)
- **Safety invariant:** Sensitive / identity-hiding grievances, missing authority, or confidence `< 0.70` **always** route to human review. Never auto-reject or auto-close sensitive cases.

**Success example (eligible routine request):**
```json
{
  "eligible_for_dispatch": true,
  "permitted_action": "DISPATCHED_TO_EMPLOYEE",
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

## Boundary 4 — D1 → D3: Proposed Action Request & Approval Contract

**Existing code:** `app.features.department_ai.action_policy_and_execution`, `app.features.department_ai.phase4_schemas` (`ApprovalActionType`, `ApprovalStatus`, `AiActionApprovalRecord`)

**Minimum agreed fields:**
- `grievance_id` (`uuid`), `expected_case_version` (`int`)
- `idempotency_key` (`str`) / operation ID
- `tool_name` (`status.propose | assignment.propose | copilot_draft_reply | verify_resolution | supervisor.delegate`)
- `action_type` (`ApprovalActionType`), `action_digest` (`str`, SHA-256 of canonicalized payload)
- `approval_id` (`uuid | None` when required), `trace_id` / `employee_run_id` (`uuid`)
- Only D3's transition/assignment service changes operational state.

**Success example:**
```json
{
  "grievance_id": "00000000-0000-4000-8000-000000000101",
  "expected_case_version": 2,
  "idempotency_key": "approval:00000000-0000-4000-8000-000000000501:exec:v1",
  "tool_name": "status.propose",
  "action_type": "PROPOSE_STATUS_TRANSITION",
  "action_digest": "sha256:...",
  "approval_id": "00000000-0000-4000-8000-000000000501",
  "employee_run_id": "00000000-0000-4000-8000-000000000601",
  "result_status": "EXECUTED"
}
```

**Failure example (stale version / unauthorized):**
```json
{
  "result_status": "DENIED",
  "error_code": "VERSION_CONFLICT",
  "http_status": 409,
  "retryable": false,
  "safe_detail": "Case version changed before action execution; reload and re-evaluate."
}
```

---

## Boundary 5 — D2 ↔ D3: Evidence & Dispute Review

**Minimum agreed fields:**
- D2 supplies scoped `evidence_id` (`uuid`), `purpose`, `mime_type`, `limitations` (`str | None`) — never raw bucket paths.
- D3 returns authorized signed-URL access grant (or `403`), `dispute_status`, `review_reference`, `safe_error`.
- **Safety invariant:** Citizens cannot directly flip case status to `REOPENED` or read internal staff evidence.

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

## Boundary 6 — D1 → D2 & D3: Events, Trace & Embedded UI Fields

**Existing code:** `TriageExecutionEventSummary`, `DepartmentWorkExecutionRecord`, `frontend/src/features/department-ai/types.ts`

**Minimum agreed fields:**
- `run_id` (`uuid`), `step` (`str`), `safe_summary` (`str` — PII/secret-redacted via `sanitize_safe_summary`)
- `tool_name` / `tool_result` (redacted structured summary, never raw prompts/private notes/identities)
- `timestamp` (ISO-8601 UTC), `correlation_id` (`uuid`), `visibility` (`"public" | "staff_restricted"`)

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
