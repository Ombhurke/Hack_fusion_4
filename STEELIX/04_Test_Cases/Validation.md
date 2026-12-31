# Reproducing the checks

Use the [test cases](Test_Cases.pdf) for the inputs, steps and expected results. Use the [setup guide](../06_Setup_Instructions/Installation_Guide.md) to prepare Python and the frontend packages. The historical backend batches below ran in an offline reconstruction of the submission based on master `1cfe9bc` with the submitted mobile sources and two runtime edits.

## Policy fixtures

From the `STEELIX` root, run `python 04_Test_Cases/check_examples.py 01_Source_Code`. It compares [nine inputs](Sample_Test_Data/policy_examples.json) with expected department, deadline length, review and follow-up flags. The V4 quality cases also verify identity protection. All nine passed in the current checkout. The historical offline oracle evaluated 24,000 V2–V4 rows without a parse error. The [aggregate CSV](Sample_Test_Data/policy_run.csv) records selected counts from that run.

[Incident examples](Sample_Test_Data/incident_examples.csv) supply the timeline for the manual recurrence test. Use your own test photos for the field-evidence case.

## Backend

The current submission passed 17 tests across `test_policy_updates_v2_v4.py`, `test_dev_a_a2_simulator.py` and `test_dev_a_a3_grouping.py` in an isolated copy with the original application layout. Run these suites from the assembled backend so their relative paths resolve to the policy fixtures.

From `backend` with the virtual environment active, run these batches separately.

```powershell
python -m pytest -q tests/test_policy_updates_v2_v4.py tests/test_dev_a_a1_oracle.py tests/test_dev_a_a2_simulator.py tests/test_ai_b01_runtime.py tests/test_d2_day1_multilingual_intake.py tests/v4/A06 tests/test_d2_day3_evidence_comparison_and_disputes.py tests/v4/B03 tests/v4/B05 tests/test_dev_a_a3_grouping.py tests/v4/B08 tests/v4/A09 tests/test_o10_sla_escalation.py tests/test_d2_day4_mobile_retry_and_handoff.py
python -m pytest -q tests/test_operations_intelligence.py tests/test_dev_a_a4_predictive.py tests/test_c9_feedback_dispute.py tests/v4/B06 tests/v4/A04
```

Batch one recorded 52 passes and four failures. Batch two recorded 84 passes. On baseline `1cfe9bc`, rerunning the two affected files reproduced the same four failures.

| Test file | Observed result |
|---|---|
| `test_d2_day1_multilingual_intake.py` | The confirmed ticket test expected HTTP 200 and received 503 in the isolated environment. |
| `v4/A09/test_a09_disputes_and_reassignment.py` | Three assertions involve the unstaffed queue label, the staff review action and a supervisor outcome outside the current event schema. |

## Clients

From `frontend` run `pnpm exec vitest run offlineResilience offlineDrafts slaEscalation resolutionFeedbackDispute eventReplay --maxWorkers=1`. The original web source recorded 17 passes. One offline draft screen test looked for a label matching “Complaint title” and could not locate it. The offline resilience suite passed separately within this run.

From `loksuno-mobile` run `pnpm typecheck`. The TypeScript check passed. Native signing, connected provider delivery and deployment are separate from these checks.

## Portal and communication checks

From the reconstructed backend, these eight suites recorded 93 passes. They cover the officer investigation brief, Manager Agent onboarding, Sahayak, contractor replies, completion receipts, voice follow-up decisions, shared outreach and dispute handling. Some tests also appear in the earlier batches. This is a separate run and the totals overlap.

```powershell
python -m pytest -q tests/test_ai_b06_copilot.py tests/test_contractor_safety_and_receipt.py tests/test_contractor_whatsapp_replies.py tests/test_manager_agent_onboarding.py tests/test_unified_citizen_outreach.py tests/test_voice_followup_decision.py tests/test_batch01_sahayak_and_maharashtra.py tests/test_c9_feedback_dispute.py
```

The Android SDK confirmed the APK signature, package identifier, API level and ARM64 library. Use test accounts to verify the live task transfer and escalation paths. Connected checks also require a dedicated demo database, configured providers and authorized sandbox recipients. The verification runs above covered local behavior and package metadata.
