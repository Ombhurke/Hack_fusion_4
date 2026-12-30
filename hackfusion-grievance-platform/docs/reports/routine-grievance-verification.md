# Routine grievance verification

Open `/services` for four examples. For a routine case choose **Irregular water supply in Nanded** (C004, D002). A citizen with a complete verified profile can sign in and submit an actual service report separately. The examples do not create cases.

## Preview email and WhatsApp

Run these commands from the project root in PowerShell with the project virtual environment and Node on the machine.

```powershell
Set-Location backend
$env:PYTHONPATH = "..;."
.\.venv\Scripts\python.exe -m scripts.preview_messages ..\message-preview.html
```

Open the generated HTML file locally. Choose a case stage in the menu. The samples use a fictional Nanded case and include plain text, email tables, WhatsApp body text, feedback buttons and template variables. The preview runs local formatting code only. It does not check whether a recipient is eligible for delivery, exercise a provider, or activate n8n. The scheduled visit examples use representative values. A provider-approved template controls the final wording outside a chat window. The existing Meta queue only allows the configured contractor template outside the window.

Set PUBLIC_APP_BASE_URL to the public HTTPS **frontend** origin before sending to real phones. The localhost default is for development on the same computer. Citizen links use /portal/grievances/{trackingRef} and require sign-in. Workers with a confirmed, permitted pin receive the [Google Maps coordinate search URL](https://developers.google.com/maps/documentation/urls/get-started). Scheduled assignments retain the separate response and proof form. Officer-edited bodies are preserved.

For the optional n8n path, update the recipient resolver and import workflows 02, 03, 10 and 11 together. The citizen template requires the authorized grievance link supplied by the resolver. Changing the files alone does not update a running n8n instance.

## Who does what

1. Intake pins the active category policy and applies the local rule. Nanded routes C004 to D002. Kinwat and Mukhed route to D022. Kinwat also requires early review.
2. The department worker can assign an accountable officer and coordinate an inspection without waiting for approval. A published employee, active policy, verified in-scope contact and eligible officer are prerequisites. Critical, sensitive, identity-protected or locally restricted cases go to staff. A contact listing cannot authorize a contract award.
3. The worker must match the jurisdiction, category and department. Selection considers active work orders, assignments and open V4 inspections. Among workers with equal utilization the agent uses distance when the directory has base coordinates, then specialization and a stable ID. A configured service radius must be verifiable. The worker must have an eligible communication channel.
4. The email and full WhatsApp message show the confirmed service pin and a Google Maps link. A browser GPS reading must have consent and accuracy within 150 metres. An explicitly confirmed map or search pin is also supported. With only a locality, the message asks the worker to confirm the site before travelling. Outside a WhatsApp service window the existing template carries the pin in its third variable.
5. Check the work order and dispatch ID in the workflow. A queued message awaits provider acceptance. The recipient, task, dispatch and current workflow epoch must match the completion report. An unanswered call, a provider receipt or a field claim alone cannot resolve a grievance.
6. A qualifying completion report opens a seven-day feedback request in the citizen inbox. For opted-in users the worker can also queue a WhatsApp request. The citizen sees a completion claim. Private field files stay private.
7. The officer reviews the current verification cycle and evidence. Check the grievance history for the reason for each status change. An automated assignment requires a feedback cycle even when evidence has already been verified.

| Citizen response | Case handling |
| --- | --- |
| Confirmed | Ready for final officer review if required evidence is verified |
| Partly fixed or unresolved | Return to work in progress and require rework and fresh verification |
| Unsure or no reply | Keep pending and follow up |
| Late or conflicting | Review the conflict and obtain fresh confirmation |

## Officer approval

Open the grievance and review the inspection title and complaint. **Approve** accepts the displayed work order revision. When an eligible officer takes an unassigned case, assignment is part of the same transaction. Administrators must first designate an officer. Use **Request changes** to send back a plan with a reason. Cancellation is under **Order details and cancellation**.

Once approved, the running worker rechecks the case version, workflow epoch, work order revision, policy, capacity and contact permissions. For an eligible inspection, the worker sends or queues the request directly and waits for the response. A queued job does not establish delivery. A paused dispatch shows the next action in the case. Manually composed drafts and legacy proposals remain separate, and final resolution still requires an officer.

The PostgreSQL test also submits a decision on an unassigned case, verifies a duplicate click is rejected, and runs the dispatch handler against a simulated mailbox. It checks that sensitive cases and changed revisions block dispatch, and replay creates no second email. The browser approval test uses the officer decision component on a phone-sized viewport with a simulated API.

## Reproduction and limits

Use the branch's `run_project.py` with `--env-file` pointing at your private project configuration. Apply `supabase/migrations/20261231000100_effective_taluka_intake.sql` in a test deployment before checking local overrides. The checked-in migration has only been exercised against temporary tables. Check the active snapshot, worker, employee publication, field directory, mailbox and inbound webhooks before attempting a live round trip.

- From `backend`, run `python -m pytest -q tests/test_automatic_feedback.py tests/test_v4_evidence_verification_e2e.py tests/test_v4_reply_lifecycle.py tests/test_v4_consultation_lifecycle.py tests/test_v4_autonomous_execution.py`.
- For the database exercise, set `LOKSUNO_TEST_DATABASE_URL` to a dedicated migrated PostgreSQL test database containing the V4 catalog and run `python -m pytest -q tests/test_routine_flow_postgres.py`. It creates temporary tables and forces rollback. It checks intake, routing, assignment, WhatsApp reservation, dispatch correlation, verification requests, feedback effects and the officer status write. The test substitutes queue functions and supplies a planned work order, synthetic directory entries, a simulated Gmail receipt, field completion and evidence counts. The audit and evidence finalization adapters are mocked. Live classification, real field work and the signed-in HTTP journey remain unverified.
- From `frontend`, run `pnpm exec playwright test --workers=1`. Chromium uses port 5198. The feedback test mounts the production component with a simulated session and API. The other journeys cover routing examples, login entry and support guidance.
- Live delivery checks used only the approved test destinations. Gmail accepted the message. Meta returned expired-token error 190/463. Refresh `META_WHATSAPP_ACCESS_TOKEN` locally. Verify the destination in the Twilio trial account linked to the ElevenLabs sender. The independent Twilio call ended with `no-answer`. None of these results verifies a completed live conversation.

The reference for routing and protected-case behavior is the HackFusion 4 Category Master and local rules, together with [the pilot agreement](../v4/A01/pilot_and_policy_agreement.md). No historical jobs were replayed.

## Branch validation

The targeted backend run passed 266 tests. The optional PostgreSQL exercise passed separately, and all four original Chromium tests passed. Frontend TypeScript checks, targeted ESLint and Python import and name checks passed. The initial full backend run recorded 1,381 passes, 75 failures and 62 skips. The full suite has not been rerun since the fixes, so the remaining failure count is unknown.

Reproduce the targeted backend run from `backend` with the project virtual environment active.

```powershell
python -m pytest -q --tb=short --disable-warnings tests/test_v4_autonomous_execution.py tests/test_v4_policy_automation_matrix.py tests/test_v4_lifecycle_coordination.py tests/test_voice_bridge.py tests/test_voice_predefined_call.py tests/test_whatsapp_e2e_wiring.py tests/test_whatsapp_canonical_e2e.py tests/test_employee_comm_runtime_e2e.py tests/test_workflow_call_contracts.py tests/test_v4_reply_lifecycle.py tests/test_group3_contractor_automation.py tests/test_v4_consultation_lifecycle.py tests/test_v4_evidence_verification_e2e.py tests/test_v4_reply_hardening.py tests/test_whatsapp_hardening_regression.py tests/test_meta_whatsapp_transport.py tests/test_d2_day1_multilingual_intake.py tests/test_g1_location_persistence.py tests/test_automatic_feedback.py tests/test_o3_status_transitions.py tests/test_ab_integration.py tests/test_abc_integration.py tests/test_dev_b_phase4_acceptance.py tests/test_department_ai_phase5_email.py tests/test_d2_day2_classification_and_incidents.py tests/test_dev_b_phase3_unified.py tests/test_group4_work_orders.py tests/test_contractor_whatsapp_replies.py tests/test_meta_whatsapp_cloud.py tests/test_whatsapp_controlled_lifecycle.py tests/test_whatsapp_integration.py tests/test_whatsapp_media_recovery.py tests/test_whatsapp_phone_verification.py
```
