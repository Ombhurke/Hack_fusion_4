# A01 Baseline Audit (`master @ d118e706b002bfb697cc3c8a487193e556ffa55e`)

- **Audited Date / TZ:** `2026-12-25` (`Asia/Kolkata`)
- **Default Branch & Selected SHA:** `master` @ `d118e706b002bfb697cc3c8a487193e556ffa55e` (`fix(ai-support): complete typed session resume contract and two-draft tests`)
- **Developer A Working Branch:** `jk-verified` (cleanly branched from `d118e706`)
- **Remote Branches Observed:** `origin/master`, `origin/integration-loksuno-ai`, `origin/browser-extension`, `origin/jk`, `origin/laggy-start`, `origin/ux-changes`
- **Untracked Inputs in Workspace:** `LokSuno_v4_1_Two_Developer_Playbook.pdf`, `LokSuno_Contractors_Template.xlsx`, `LokSuno_Contractors_Synthetic.xlsx`

---

## 1. Active Backend Routers (`backend/app/main.py`, `/api/v1`)
All 41 routers mounted cleanly in `create_app()`:
- Core / Citizen / Officer / Admin: `health`, `citizen`, `audit`, `consent`, `officer_dashboard`, `assignments`, `status_transitions`, `sla`, `activity_timeline`, `officer_communication`, `temporal_geo`, `officer_queue`, `officer_workload`, `officer_workload_calendar`, `officer_audit`, `corrections`, `officer_pivot`, `officer_trends_scorecards`, `officer_performance`, `public_transparency`, `public_grievances`, `report_exports`, `identity_anonymisation`, `access_hierarchy`, `evidence_redaction`, `retention_policies`, `evidence_derivatives`, `bulk_assignment`, `sla_escalation`, `reassignment`, `internal_notes`, `supervisor_review`, `notifications`, `event_replay`, `open311`, `admin`.
- AI Subsystems: `ai_case`, `ai_support`, `department_ai` (which includes `email_router`, `ki_router`, `ops_router`, `agent_ops_router`, plus `fieldwork_router`), and `public_info`.

---

## 2. Configured Employee Personas & Canonical Case States
- **Four Active Departmental Employees (`backend/scripts/configure_four_demo_employees.py`):**
  - `D001` Public Works Department -> *Road & Infrastructure Coordinator*
  - `D002` Water Supply Department -> *Water Service Coordinator*
  - `D003` Sanitation Department -> *Sanitation Coordinator*
  - `D005` Electricity Distribution Department -> *Electrical Service Coordinator*
- **Canonical Case Statuses (`app/features/status_transitions/schemas.py`):**
  `DRAFT`, `SUBMITTED`, `TRIAGE_PENDING`, `NEEDS_CLARIFICATION`, `ASSIGNED`, `IN_PROGRESS`, `RESOLUTION_PENDING_REVIEW`, `RESOLVED`, `REOPENED`, `CLOSED`.
- **Fieldwork Task States (`app/features/department_ai/fieldwork_service.py`):**
  `WAITING_HUMAN_ACTION`, `WAITING_APPROVAL`, `WAITING_FIELD_RESPONSE`, `READY_FOR_VERIFICATION`, `COMPLETED`, `BLOCKED`, `CANCELLED`.
- **Workflow Worker Modes (`app/jobs/workflow_worker.py`):**
  - Lease-fenced execution of `classify_and_route_grievance`, `proactive_agent_investigation`, and `WORK_ITEM_JOB_TYPES` (legacy `department_ai_turn` fails non-retryably by design).
  - Bounded concurrency (`workflow_worker_max_concurrency=4`, `per_department=1`, `per_provider=4`), heartbeat interval (`30s`), lease duration (`120s`), priority aging boost (`300s`), exponential retry backoff & `DEAD_LETTER`, plus periodic `run_staged_evidence_cleanup`, `run_proactive_sweep`, `activate_due_department_splits`, and `run_policy_monitor_cycle`.

---

## 3. Environment & Dependency Audit
- Python `3.15.2` in `backend/.venv`. `openpyxl` and `shapely` are **not** installed in `backend/.venv` (std-lib `zipfile` + `xml.etree.ElementTree` handles XLSX without extra installs, matching `fieldwork_contacts.py`).
- External/proactive flags defaulting `false` in code (`config.py` & `ai_support/config.py`): `proactive_monitoring_enabled=False`, `enable_cnn_image_similarity=False`, `enable_deterministic_intake_fast_path=False`, `p6_export_policy_enabled=False`, `public_information_lookup_enabled=False`, `policy_monitoring_enabled=False`, `policy_publication_enabled=False`, `policy_notifications_enabled=False`.

---

## 4. Recorded Baseline Verification & Pre-Existing Failures (Prior to A01 Additions)

| Check Command | Outcome on `d118e706` | Recorded Pre-Existing Failures / Gaps |
| --- | --- | --- |
| `backend/.venv/Scripts/python.exe -m ruff check .` | **67 errors** (exited `1`) | All 67 pre-existing on `master` (e.g., `execution_explorer.py`, `configure_four_demo_employees.py`). |
| `backend/.venv/Scripts/python.exe -m pytest -q` | Collection interrupted (`1 error`) | `tests/test_i8_boundary_import.py` fails to collect (`ModuleNotFoundError: No module named 'shapely'`). |
| `backend/.venv/Scripts/python.exe -m pytest --ignore=tests/test_i8_boundary_import.py -k "not postgres and not hosted_supabase" -q` | **699 passed, 1 failed, 10 skipped, 16 deselected** | `tests/test_source_import.py::test_source_csv_dry_run_validation_passes` fails SHA-256 assertion on Windows checkout (`df3d758d...` vs `b4d2be04...`). |
| `frontend/ pnpm lint` (`eslint .`) | **Passed** (`0` errors) | None |
| `frontend/ pnpm typecheck` (`tsc -b --noEmit`) | **Passed** (`0` errors) | None |
| `frontend/ pnpm test -- --run` | **94 passed, 8 failed test files** (`363 passed / 12 failed` of `375`) | Pre-existing failures on `d118e706` (including 2 in `grievanceReceipt.test.tsx`). |
| `frontend/ pnpm build` | **Passed** (`✓ built in 1.47s`) | None |

---

## 5. Known Reference Gaps Tracked Explicitly
1. **Unattached Document:** The *47-page Final v4 Specification* cited on Playbook p. 1 is absent from this checkout. Where Playbook v4.1 leaves detailed payload semantics to that spec, A01 publishes minimal conservative `C1–C7` definitions compatible with existing backend types and marks them `PROPOSED_LOCAL_V1` pending B01 feedback and spec verification.
2. **Confirmed Code Gaps from Playbook p. 2:**
   - `fieldwork_service.py`: `dispatch_fieldwork_email` currently returns `MANUAL_COPY` / `501` path -> target for `A07`.
   - `ai_case/resolution_service.py`: text & metadata-only verification -> target for `B03`.
   - `feedback_dispute_service.py`: default `PendingO3TransitionAdapter` returns `PENDING_O3_ENGINE` -> target for `A09`.
