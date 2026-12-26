# B01 — Route, Permission, and UX Audit Matrix

- **Branch / Base:** `feat/v4-b-sprint` from `origin/jk-verified @ 624cc44` (descended from `master @ d118e70`)
- **Contract Reference:** `contracts/v4` (`1.0.0`)

## Four-Role Surface Inventory

| Role | Primary Routes (`routeRegistry.ts`) | Existing Screen | Write Capability | Notes / Gaps Addressed in Wave 3 |
|---|---|---|---|---|
| Citizen | `/portal`, `/portal/grievances/new`, `/portal/grievances/:ref`, `/portal/assistant`, `/portal/map`, `/portal/settings` | `CitizenPortal`, `NewGrievanceScreen`, `GrievanceDetailScreen`, `CitizenSupportCompanion` | Manual filing, Sahayak two-draft resume, attachment staging, feedback/dispute | Add v4 milestone timeline, 7-day citizen consultation card, proof access, and honest notice receipts (B05/B09) |
| Officer | `/officer/inbox`, `/officer/grievances`, `/officer/grievances/:ref`, `/officer/ai`, `/officer/insights`, `/officer/team`, `/officer/settings` | `OfficerInboxPage`, `OfficerWorkQueuePage`, `OfficerCaseWorkspace`, `OfficerAiCapabilitiesPage` | Case transitions, fieldwork tasks, resolution proof upload, dispatch fallback | Embed A's signed panels (`V4IncidentMapAndGroupsPanel`, `V4WorkOrdersPanel`, `V4DispatchAndReplyPanel`, `V4DecisionPanel`) + B02/B03 proof intake & assessment views (B09) |
| Supervisor | `/officer/inbox?tab=escalations|closure_disputes|ai_approvals|related_incidents`, `/officer/team`, `/officer/insights` | `AuditComparisonPanel`, `OfficerTeamPage`, `SupervisorOverviewPanels` | Escalations, dispute review, team view | Mount B07 Independent Review Desk, B08 Recurrence watch panel, and A09 `V4ReopenAndReassignmentPanel` (B09) |
| Platform Admin | `/admin/operations`, `/admin/people`, `/admin/departments`, `/admin/ai`, `/admin/governance`, `/admin/settings`, `/admin/executions` | `AdminOperationsPage`, `AdminPeoplePage`, `AdminDepartmentsPage`, `AdminAiEmployeesPage`, `AdminExecutionExplorerPage` | Staff assignments, employee config/publish/rollback, Explorer trace shares | Mount A05 `V4DirectoryReviewAndEligibilityPanel`, A10 `V4TraceAndTelemetryPanel`, and versioned v4 Employee Policy Studio (B09) |

## Cross-Cutting Audit Findings
- **i18n (`en`, `hi`, `mr`):** Existing dictionaries in `frontend/src/i18n/` (`locales.ts`, `controlledCatalog.ts`, `LocaleContext.tsx`) are tested by `i18n.test.ts` and `hardcodedStrings.test.ts`. All new B views will ship `en`/`hi`/`mr` labels.
- **Sahayak two-draft preservation:** `d118e70` established typed `SupportSessionResponse` (`active_draft_id`, `draft_version`, `draft_summaries`) with `test_ai_support_resume_contract.py` and `supportResumeContract.test.tsx`. Zero regressions allowed during B09/B10.
- **Three source gaps confirmed in Playbook p. 2:**
  1. `fieldwork_service.py` mail fallback (`MANUAL_COPY` / `501`) — addressed by A07 (`V4DispatchAndReplyPanel`), B09 mounts it honestly.
  2. `ai_case/resolution_service.py` previously lexical/metadata-only — upgraded in **B03** with versioned 4-department rubrics and grounded visual/service evidence checks.
  3. `feedback_dispute_service.py` pending-only adapter — upgraded by A09 (`reopen` policy adapter), B09 mounts `V4ReopenAndReassignmentPanel`.
- **Absent reference dependency:** Separate *47-page Final Architecture & Reliability Specification v4* PDF is not present in this checkout (also noted in `docs/v4/A01/baseline_audit.md`). Implementation follows Playbook V4.1 (`pp. 1–36`), `AGENTS.md`, `README.md`, and `contracts/v4` v1.0.0.
