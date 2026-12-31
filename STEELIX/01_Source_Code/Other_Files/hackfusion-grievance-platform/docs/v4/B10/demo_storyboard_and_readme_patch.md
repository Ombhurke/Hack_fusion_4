# B10 — Demo Storyboard & README Patch (For Developer A Integration)

## 2–5 Minute Walkthrough (Labeled Simulation / Virtual Clock)
1. **Citizen (`en`/`hi`/`mr`):** Open `V4RolePortalsWorkspace` → Citizen tab. Show `"Repair reported • please verify"`, 4 independent clocks (Official SLA, Acknowledgement, Committed completion, Citizen 7-day verification deadline), read-only proof viewer, and distinct notification delivery receipts (`sent` vs `delivered`). Confirm two-draft Sahayak preservation (`d118e70`).
2. **Officer — Roads Pilot (`D001`):** Show `V4DecisionPanel` holding `R03` (`MISSING_REQUIRED_PROOF`, approval unchecked by default), wrong-road photo rejection (`X27`), approved shared repair reuse (`X28`), `V4DispatchAndReplyPanel` honest `MANUAL_COPY` fallback when SMTP is unconfigured, and `V4IncidentMapAndGroupsPanel`.
3. **Supervisor — Water Pilot (`D002`) & Dispute:** Show `CoverageAndLocalFailurePanel` displaying **`4/5`** coverage (3 confirmed, 1 localized `branch-b` failure, 1 timeout — silence never counted as agreement), `IndependentReviewDeskPanel` (`HOLD_NO_REVIEWER` & repeat-denial adjudication `X24`), `V4ReopenAndReassignmentPanel`, and read-only `RecurrenceWatchPanel` preserving prior official status.
4. **Admin — Policy Studio & Trace:** Show `EmployeePolicyStudioPanel` (4 presets `D001/D002/D003/D005`, compatible model dropdown, validate/simulate/publish/rollback with authority gate), `V4DirectoryReviewAndEligibilityPanel`, and `V4TraceAndTelemetryPanel` (`PENDING_CONTEST_PROOF`).

## Suggested README Patch (for A to merge into root `README.md`)
- Document `contracts/v4` (`1.0.0`), Developer A (`jk-verified`) and Developer B (`feat/v4-b-sprint`) modules, virtual clock (`Asia/Kolkata` `2026-12-25`), and explicit pilot limitations (live Supabase migrations, SMTP/Gmail credentials, multimodal vision provider, and remote LangSmith URL remain gated off).
