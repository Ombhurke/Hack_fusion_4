# LokSuno v4 Ticket A04 Handoff — Shared Incident Coordination

## 1. Assignment & Branch Context
- **Owner:** Developer A (`Jaykrishna`)
- **Ticket:** `A04` — Shared incident coordination (`Phase 2 / CP06 / G08, G14`)
- **Branch:** `jk-verified` (following A03 commit `37f6ed4`)
- **Additive Migration:** `supabase/migrations/20261226000300_v4_a04_shared_incidents.sql` (strictly ordered after `20261226000200_v4_a03_investigation_and_ownership.sql`)

## 2. Exported Interfaces & Modules
- **`backend/app/features/v4_incidents/`**:
  - `schemas.py`: `IncidentReportCandidate`, `CandidateMatchExplanation`, `LinkedCaseProjection`, `DepartmentalIncidentTask`, `IncidentRecordView`, `IncidentMapFeature`, `MapAndListProjection`, `AggregateMutationBlockedError`, `CrossDepartmentVisibilityError`.
  - `matching.py`: `evaluate_candidate_match` (evaluates department boundary, category, `asset_id`, `segment_key`, `service_topology_key`, and time window before semantic/image similarity; explains near matches and flags ambiguous cases for review while keeping nearby distinct potholes/water defects separate).
  - `service.py`: `SharedIncidentCoordinator` publishing `incident_id`, `scope_revision`, `lead_department_code`, `lead_owner_id`, `linked_cases` (independent case refs, audiences, proof scopes, deadlines), `tasks` (separate departmental tasks + supervisor-approved cross-department metadata), `authorized_cohort_refs`, `unlink_case` (during active consultation), `record_b06_failure_segments` (`B06` & `C4` snapshot consumer), `attempt_aggregate_case_status_mutation` (`AggregateMutationBlockedError`), and `project_map_and_list` (suppressing sensitive and small cohorts publicly).
- **`backend/app/features/department_ai/v4_incident_adapter.py`**:
  - `candidate_from_server_incident` and `coordinate_server_candidates` bridging `ServerIncidentCandidate` cleanly without altering existing `incident_repository.py` / `incident_service.py` APIs.
- **Scoped UI Export (`frontend/src/features/v4-incidents/`)**:
  - `V4IncidentMapAndGroupsPanel.tsx`, `types.ts`, `index.ts`, `v4Incidents.test.tsx`: Accessible map + equivalent list projection with merge rationale, affected scope, per-task status, failed-segment flags, privacy suppression notice, and role-gated link/split/review actions (`App.tsx` preserved untouched).
