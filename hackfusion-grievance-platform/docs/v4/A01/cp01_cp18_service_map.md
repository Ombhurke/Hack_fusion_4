# A01 Service & Contract Map — CP01–CP18 & M1–M8 (`master @ d118e706`)

> Maps the v4.1 Two-Developer Playbook milestones (**M1–M8**) and control points (**CP01–CP18**) to actual services, schemas, roles, and receipts verified on branch `master` (`d118e706b002bfb697cc3c8a487193e556ffa55e`).
> **Tracked Unknown:** The separate *47-page Final v4 Specification* PDF referenced on Playbook p. 1 is not present in this checkout; behavioral rules not explicitly enumerated in Playbook v4.1 (pp. 1–36) remain tracked for confirmation before Phase 4 cutover.

---

## CP01–CP18 Mapping Matrix

| CP | Lifecycle Stage | Status | Existing Code / Schema in Repo | Role / Auth | Observable Receipt & Next Extension |
| --- | --- | --- | --- | --- | --- |
| **CP01** | Canonical intake & initial classification trigger | `reuse` | `app/services/grievance_intake_service.py` (`create_grievance_record_in_tx`), `app/api/v1/citizen.py` (`POST /grievances`), `app/jobs/workflow_worker.py` (`classify_and_route_grievance`) | `citizen` / `staff` / `loksuno_service_worker` | Returns `(grievance_id, tracking_ref)` + idempotency key + `audit_events` row + `C1EventEnvelope("intake.committed")` (`A02`/`A03`) |
| **CP02** | Urgency, sensitivity, identity-hiding, category policy enforcement | `extend` | `catalog_grounding.py`, `classification_service.py` (`POLICY_VERSION`, `CONFIDENCE_REVIEW_THRESHOLD=0.7`), `category_master` | deterministic backend | Blocks auto-closure on sensitive/identity-hidden cases; `A03` adds pre-enrichment privacy gate emitting `C2CaseTaskPacket` |
| **CP03** | Asset, landmark, jurisdiction & zone scoping | `extend` | `geocoding_service.py`, `service_area_service.py`, `department_routing_overrides`, `contracts/v4/c2_cases_and_tasks.py` | `officer` / `system` | Preserves `BROWSER_GPS_CONFIRMED` vs `LOCALITY_FALLBACK`; `A03`/`A05` add ward/asset owner ambiguity routing |
| **CP04** | Initial & supplementary private proof intake | `extend` | `evidence_service.py`, `evidence_derivatives/`, `evidence_redaction/`, `lifecycle_evidence_service.py` | `citizen` / `officer` | Produces EXIF-stripped storage row + SHA-256; `B02` emits `C3ProofAssessmentPacket` (`C3EvidenceRef`) |
| **CP05** | Multi-signal investigation & proof rubric evaluation | `extend` | `department_ai/agent_runtime.py`, `knowledge_service.py`, `ai_case/resolution_service.py`, `ai_case/copilot_service.py` | `officer` / `supervisor` | Currently metadata/text-based in `resolution_service.py`; `A03` + `B03` join bounded reads with versioned rubric verdicts (`C3`) |
| **CP06** | Shared incident detection & per-case accountability | `extend` | `department_ai/incident_service.py`, `incident_repository.py`, `app.incident_grievance_links`, `ai_case/related_incidents_service.py` | `officer` / `supervisor` | `auto_merged=False` preserved; `A04` adds incident-level locking, single lead & per-task status (`C2`) |
| **CP07** | Contractor / internal crew eligibility check | `extend` | `department_ai/fieldwork_contacts.py`, `fieldwork_service.py` (`ContactMatchResponse`, 7-field preview) | `officer` / `admin` | Playbook pp. 31–34 requires **22-column (`A–V`)** validation, expiry/capacity blocking & atomic publish (`A05` + `C2`) |
| **CP08** | Work-order DAG planning & officer approval | `extend` | `department_ai/fieldwork_service.py` (`CreateFieldWorkTaskRequest`), `approval_service.py`, `action_policy_and_execution.py` | `officer` / `supervisor` | Currently flat task records; `A06` adds DAG cycle rejection (`validate_c2_task_dag`), prerequisites & `C2RequiredTaskSpec` |
| **CP09** | Work-order dispatch & citizen milestone notice queue | `extend` | `fieldwork_service.py` (`dispatch_fieldwork_email` -> `MANUAL_COPY` / 501), `email_outbound_service.py`, `notifications/service.py` | `officer` / `system` | Gap confirmed on `master`: bind fieldwork email explicitly to `execute_approved_email_send` + `C7NotificationReceipt` (`A07`/`B04`) |
| **CP10** | Field reply correlation, bounce & missed commitment | `extend` | `fieldwork_contacts.py` (`interpret_field_reply`, `is_auto_reply_or_loop`), `fieldwork_service.py` (`IngestFieldReplyRequest`) | `officer` / `system` | `A07` connects reply digest, attachment handoff to `B02`, `READY_FOR_VERIFICATION` & independent reminder timers |
| **CP11** | Post-work evidence verification & physical proof gating | `missing` (bridge) | `lifecycle_evidence_service.py`, `fieldwork_service.py`, `B03` rubrics | `officer` / `independent_reviewer` | Requires `B02`+`B03` versioned proof binding against exact `task_id` before opening citizen round (`C3`) |
| **CP12** | Operational restoration check (water schedule / utility) | `missing` | `B03` (`BF/v4_rubrics/`) + `public_info` advisories (`public_info/authority_ranking.py`) | `officer` / `supervisor` | `B03` separates visual photo checks from supply-log operational continuity verification (`C3`) |
| **CP13** | Seven-day citizen verification round & coverage | `missing` | `B05` (`BF/v4_consultation/`) + `B06` (`BF/v4_coverage/`) + `A02` virtual timers (`C1`/`C4`) | `citizen` / `system` | Needs per-cycle cohort freeze (`C4`), non-blocking timer wakes (`C1`) and "Repair reported • please verify" EN/HI/MR (`B04`) |
| **CP14** | Independent review desk & canonical rule engine | `extend` | `supervisor_review/`, `status_transitions/` (`ALLOWED_TRANSITIONS`), `B07` (`BF/v4_review/`) + `A08` (`BF/v4_decisions/`) | `supervisor` / `independent_reviewer` | `B07` issues `C5ReviewDecisionReceipt` with SHA-256 packet digest + expiry; `A08` enforces ordered `R00–R10`, `R99` |
| **CP15** | Atomic status commit, notifications & audit | `extend` | `status_transitions/service.py`, `audit/service.py` (`append_audit_event`), `notifications/service.py` | `officer` / `supervisor` / `AI_SYSTEM` (`R08` only) | Commits `C5` transition + audit + `C7` intents together; `A08` produces `C6` close receipt |
| **CP16** | Citizen post-resolution dispute & safe reopening | `extend` | `feedback_dispute_service.py` (`PendingO3TransitionAdapter` -> `PENDING_O3_ENGINE`), `reassignment/` | `citizen` / `supervisor` | Gap confirmed on `master`: default adapter leaves dispute pending; `A09` wires `CanonicalTransitionPort` to new epoch (`C6`) |
| **CP17** | Post-resolution asset watch & recurrence radar | `missing` | `B08` (`BF/v4_recurrence/`), `browser-extension` reference `relapse_radar` | `supervisor` / `system` | `B08` monitors category-bounded read-only watches via `C6`/`C1` and routes candidates to `A09` without fan-out reopening |
| **CP18** | Reassignment, accountability preservation & external trace | `extend` | `reassignment/`, `department_ai/execution_explorer.py` (`admin_get_grievance_trace_meta`), `public/AgentOperations` trace viewer | `supervisor` / `admin` / `public_synthetic` | `A09` avoids conflicted owners; `A10` exports redacted synthetic `C7ExternalSanitizedTrace` verified via logged-out browser |

---

## M1–M8 Milestone Ownership Summary
- **M1** Contractor directory & 22-column Excel/CSV intake: **A05** (`contracts/v4/c2_cases_and_tasks.py`)
- **M2** Private proof & rubric evidence checks: **B02 / B03** (`C3`)
- **M3–M5** Seven-day citizen verification rounds & localized coverage: **B05 / B06** (`C4`)
- **M6** Canonical rule engine (`R00–R10`, `R99`) & physical/digital commit gate: **A08** (`C5`)
- **M7** Disputes, new epochs & accountable reassignment: **A09** (`C6`)
- **M8** Milestone notification delivery & sanitized trace projection: **B04 / A10** (`C7`)
