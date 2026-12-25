# A09 Disputes and Reassignment Handoff (Developer A)

- **Branch / Ticket**: `jk-verified` / **A09** (Phase 4 / M7, CP16 & CP18, G10, G11, X24, X29)
- **Owned Paths Delivered**:
  - `supabase/migrations/20261226000800_v4_a09_disputes_and_reassignment.sql` (`app.v4_reopen_receipts`, `app.v4_reassignment_decisions` with `FORCE ROW LEVEL SECURITY`)
  - `backend/app/core/config.py` (`dispute_policy_profile: Literal["municipality", "contest"] = "municipality"`)
  - `backend/app/features/reassignment/v4_policy.py` (`select_reassignment_target`, `RosterOfficerCandidate`, `ReassignmentSelectionResult`) & `reassignment/__init__.py`
  - `backend/app/services/v4_dispute_reopen.py` (`V4DisputeAndReopenService`, `link_recurrence_without_fanout`, `B09AssignmentQueueExport`, `C6`/`C7` atomic emissions)
  - `backend/app/services/feedback_dispute_service.py` & `backend/app/api/v1/citizen.py` (`ContestO3TransitionAdapter`, `get_dispute_transition_port`)
  - `frontend/src/features/v4-reopen/` (`types.ts`, `V4ReopenAndReassignmentPanel.tsx`, `index.ts`, `v4Reopen.test.tsx`)
  - `backend/tests/v4/A09/test_a09_disputes_and_reassignment.py`

## Verification Summary
- Preserves existing C9 municipal coverage tests (`PendingO3TransitionAdapter`) via explicit `dispute_policy_profile` configuration while enabling `ContestO3TransitionAdapter` (`actor_role="officer"`, `actor_kind="system"` — no supervisor impersonation).
- `V4DisputeAndReopenService` proves: identical dispute replay (`G10`), stale epoch/resolution rejection, pre-resolution reassessment routing, missing attachment correction requests, repeated confirmed failure escalation to independent review (`X24`), alternative officer preference vs single eligible prior officer retention (`X29`) vs named supervisor queue escalation (`G11`), age/attempt preservation, timer/work-order/approval cancellation, and non-fanout recurrence linking.
