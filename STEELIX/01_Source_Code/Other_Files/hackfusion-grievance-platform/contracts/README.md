# LokSuno Shared Contract Package (`contract v1` / `1.0.0`)

- **Publisher / Single Writer:** D1 (Om — AI and integration lead)
- **Base Commit:** `4a7d1e0ba4644c168a19b4b3f767607bda37a28b` (`redesign`)
- **Active D1 Branch:** `feat/ai-lead`
- **Status:** `PUBLISHED_SINGLE_SOURCE` — no routine sign-off required; D2 and D3 build independently against these identical read-only copies.

## Contents
- `G1_INTERFACE_CONTRACT_v1.md` — Canonical field definitions + 1 success & 1 failure example per boundary (`B1`–`B6`).
- `schemas/g1_boundaries_v1.json` — Machine-readable schema index aligned with live backend Pydantic models.
- Compatibility test suite (in repository): `backend/tests/test_g1_contract_compatibility.py`.

## File Ownership Summary
- **D1 (`feat/ai-lead`):** `contracts/`, `backend/app/main.py`, `frontend/src/App.tsx`, `backend/app/jobs/workflow_worker.py`, `backend/app/features/department_ai/` (except the 3 D2 files below), `frontend/src/features/department-ai/`, `frontend/src/features/agent-operations/`.
- **D2 (`feat/citizen-evidence`):** `ai_support/`, `ai_case/`, `department_ai/{cnn_image_evaluator.py,incident_service.py,incident_repository.py}`, `services/{grievance_intake_service.py,evidence_service.py,evidence_validation.py}`, `citizen-portal/`, `ai-support/`, `ai-case/`, `incident-intelligence/`, `evidence/`, `feedback-dispute/`, `ResolutionFeedbackDisputePanel.tsx`.
- **D3 (`feat/operations`):** `access_hierarchy/`, `assignments/`, `bulk_assignment/`, `reassignment/`, `status_transitions/`, `supervisor_review/`, `sla/`, `sla_escalation/`, `notifications/`, `officer_dashboard/`, `services/{lifecycle_evidence_service.py,feedback_dispute_service.py,admin_service.py}`, `officer-portal/`, `officer-dashboard/`, `supervisor-review/`, `admin/`.
- **Frozen:** `.env`, login/shared auth, global CSS, `loksunoApi.ts`, lockfiles.

## How to Verify Compatibility
From `backend/`:
```powershell
.\.venv\Scripts\python.exe -m pytest tests/test_g1_contract_compatibility.py -v
```

## When to Notify D1
Send a message **only** for a genuine breaking field mismatch (with failing example), a file collision, or a database/safety issue. Routine progress goes in one daily update:
`Role | commit or patch | contract version | completed work | tests passed or skipped | wiring needed | genuine blockers`
