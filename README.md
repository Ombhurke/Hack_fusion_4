<div align="center">

# LokSuno

**Grievance redressal for Nanded district** · Team STEELIX · HackFusion 4.0

[Evaluation guide](STEELIX/02_Documentation/README.md) · [Project overview](STEELIX/02_Documentation/Project_Overview.pdf) · [Architecture](STEELIX/02_Documentation/Architecture_Diagram.png) · [Test cases](STEELIX/04_Test_Cases/Test_Cases.pdf) · [Presentation](STEELIX/05_Presentation/Project_Presentation.pptx) · [Installation](STEELIX/06_Setup_Instructions/Installation_Guide.md)

[Android installation](STEELIX/06_Setup_Instructions/Installation_Guide.md#install-on-android) · [Agent roles](#three-portals-one-grievance) · [Calls and automation](#email-whatsapp-and-phone-calls) · [Citizen feedback](#how-feedback-changes-the-outcome) · [Seven extensions](#seven-hackfusion-extensions)

<img src="STEELIX/01_Source_Code/Frontend/Web/public/images/landing/night.webp" width="790" alt="Illustration of Nanded at night from the LokSuno landing page">

</div>

> **Android demo** · Get `app-universal-debug.apk` from Team STEELIX · [Phone setup](STEELIX/06_Setup_Instructions/Installation_Guide.md#install-on-android)
>
> **ARM64 · Android 7.0+ · 306 MB** · Install the citizen app directly on your phone. Open the APK from Downloads and tap **Install**. Sign in, join the team’s demo network and enter the team API address in **Profile → Backend server (wireless)**. Tap **Save URL → Test connection**. Live cases use the team server. No laptop is needed for the evaluator.

## Three portals, one grievance

> **“The road near the market is flooding again. The pipe was repaired last month.”**

A resident describes the leak to **Sahayak**. The officer sees the earlier repair and the new evidence together. A department employee can coordinate a site visit while the **Manager Agent** watches for stalled work. If the resident later says the leak remains, the original case history still follows the complaint.

| Portal | AI role | What the person can do |
|:--|:--|:--|
| **Citizen** · web and Android | [Sahayak](STEELIX/01_Source_Code/Backend/app/features/ai_support/) helps in Marathi, Hindi and English. It guides the resident through a draft, asks for missing facts and explains services. | Check a location, add photos or documents, confirm the report, track its reference, exchange messages, download a receipt and dispute an outcome. |
| **Officer** · investigation | The [Investigation Copilot](STEELIX/01_Source_Code/Backend/app/features/ai_case/copilot_service.py) turns the case timeline, unanswered questions and standard procedures into an investigation checklist and draft reply. | Check the brief against the evidence and decide what to investigate. The draft stays with the officer until reviewed. |
| **Officer** · execution | The [Department AI Employee](STEELIX/01_Source_Code/Backend/app/features/department_ai/) applies its published instructions and permitted tools to the case. It can retrieve similar incidents, prepare tasks and propose outreach. | Inspect the plan, make required decisions, review field evidence and replay the sequence of events. |
| **Administrator** · operations | The [Manager Agent](STEELIX/01_Source_Code/Backend/app/features/operations_intelligence/manager_agent.py) proposes employee configurations, researches policy changes and diagnoses incidents such as stalled jobs or provider failures. | Publish department settings, inspect the incident record, manage staff access and temporarily pause a channel or reduce concurrency. |

**How the agents work together.** The officer's two tools share case context. The Copilot prepares the investigation and the Department AI Employee coordinates permitted work. The Manager Agent monitors operations across departments and leaves case decisions to authorized reviewers. Sahayak has its own citizen-facing tools and permissions.

[Open the full architecture diagram](STEELIX/02_Documentation/Architecture_Diagram.png)

![Three portals and the grievance workflow from policy checks through worker outreach to citizen feedback and escalation](STEELIX/02_Documentation/Architecture_Diagram.png)

## Follow the leaking pipe through the system

1. **Confirm the report.** The resident pins the location, describes when the water returned and attaches a photo. Web drafts can survive an interruption. The mobile client provides camera, location and offline queue tools. Each resident keeps a reference even when reports describe one incident.
2. **Route by policy.** The active policy checks the category, taluka, required details, privacy rules and deadline. Historical matches can suggest that this pipe failed before. [Incident grouping](STEELIX/01_Source_Code/Backend/app/features/v4_incidents/) and [recurrence monitoring](STEELIX/01_Source_Code/Backend/app/features/v4_recurrence/) help staff distinguish a second report of the same leak from a later failure.
3. **Coordinate the investigation.** The [coordinator](STEELIX/01_Source_Code/Backend/app/features/department_ai/supervisor_coordination_service.py) can delegate work across departments. Independent tasks can run in parallel. Dependent tasks wait for prerequisites. The [LangGraph runtime](STEELIX/01_Source_Code/Backend/app/features/department_ai/agent_runtime.py) pins the employee configuration, limits tool use and saves checkpoints. A [new answer or piece of evidence](STEELIX/01_Source_Code/Backend/app/features/department_ai/continuation_service.py) can restart the investigation.
4. **Find a worker.** For eligible field dispatch, the [assignment service](STEELIX/01_Source_Code/Backend/app/features/communications/live_local_dispatch.py) looks for an active, available worker in the responsible department, preferring a matching jurisdiction. It reuses an active assignment. If nobody is available, the officer receives an alert.
5. **Check the repair.** The field team accepts or declines the assignment and submits completion evidence. Staff can inspect before-and-after material, location and timing, then compare the repair claim with the resident's reply. The [3D command center](STEELIX/01_Source_Code/Frontend/Web/src/features/officer-portal/agenticEventMapper.ts) follows nine stages from analysis to resolution notification.

## Email, WhatsApp and phone calls

The [communication service](STEELIX/01_Source_Code/Backend/app/features/department_ai/employee_comm_orchestrator.py) checks the recipient, case version, permissions, consent and channel settings. Employee outreach requires the applicable approval. Workers can then handle delivery, record replies and schedule follow-ups. The [environment guide](STEELIX/06_Setup_Instructions/Environment_Configuration.md) lists provider settings.

| Channel | What the workflow does |
|:--|:--|
| **Email** | Department mail can turn incoming messages and attachments into case material. Outbound mail carries instructions, assignment links and updates. |
| **Meta WhatsApp** | Eligible workers receive the assignment and can accept or decline. Where disclosure is permitted and coordinates exist, the worker gets a Google Maps link. Citizen links lead to tracking or a completion receipt. |
| **Voice · Twilio and ElevenLabs** | A [follow-up check](STEELIX/01_Source_Code/Backend/app/features/voice_bridge/follow_up_decision.py) examines prior answers, consent and earlier calls before proposing a question. Voice can clarify missing details, follow up on contractor acceptance or ask whether service was restored. Sahayak also supports browser voice conversations. |

For a [shared WhatsApp and voice request](STEELIX/01_Source_Code/Backend/app/features/voice_bridge/unified_outreach.py), the first valid, confirmed answer cancels outstanding reminders on the other channel. A contradictory answer goes to review. Delivery receipts, unanswered calls and duplicate replies cannot establish that the repair succeeded.

## How feedback changes the outcome

The [completion receipt](STEELIX/01_Source_Code/Backend/app/features/contractor_automation/safety_helpers.py) asks **“Is the problem resolved?”** separately from the one-to-five-star rating.

| Citizen response | Next step |
|:--|:--|
| **Yes** | Record confirmation and check closure eligibility. Protected cases and cases requiring a final decision still go to an officer. |
| **No** | Flag the dispute for escalation and calculate the next review deadline while preserving the original service deadline. |
| **Unsure** | Ask an officer to review the evidence and clarify the result. |
| **Rating only or no reply** | Save any rating separately. Keep confirmation pending and use permitted reminders or review. |

A resident can also [dispute a resolved or closed case](STEELIX/01_Source_Code/Backend/app/services/feedback_dispute_service.py). An authorized review can reopen it under the same reference. Staff can trace the evidence, replies and decisions in the event history.

## Try a policy change in two minutes

Run the [nine offline checks](STEELIX/04_Test_Cases/check_examples.py) with the [quick start](STEELIX/06_Setup_Instructions/Installation_Guide.md#offline-quick-start). No account or network service is needed after installing the dependencies. The same Nanded pothole, reported on **29 December 2026**, produces these decisions in the supplied policy snapshots.

| Version | Responsible team | Deadline | Details required |
|:--|:--|:--|:--|
| V1 | Public Works | 3 Jan 2027 | Standard report |
| V2 | Road Inspection | 2 Jan 2027 | Nearest landmark |
| V3 | Road Inspection | 31 Dec 2026 | Landmark and whether access is blocked |
| V4 | Road Inspection | 1 Jan 2027 | Both details and the number of days the issue has persisted |

Each deadline starts on the original submission date. Select `WATER-02` in the [sample data](STEELIX/04_Test_Cases/Sample_Test_Data/policy_examples.json) to see why the same water complaint requires review in Kinwat. The [full policy run](STEELIX/04_Test_Cases/Sample_Test_Data/policy_run.csv) covers 8,000 independent examples per update.

## Seven HackFusion extensions

Follow the [test walkthrough](STEELIX/04_Test_Cases/Test_Cases.pdf) for the inputs, expected observations and implementation boundaries. Each link below goes to the source submitted for evaluation.

| # | Extension | What to inspect |
|:--:|:--|:--|
| 01 | Live policy and schema changes | [Snapshot validation, simulation and activation](STEELIX/01_Source_Code/Backend/app/features/versioned_policy/) compare the active rules with the next import. A bad V3 leaves V2 in place. |
| 02 | Adversarial inputs and prompt injection | [Input checks](STEELIX/01_Source_Code/Backend/app/features/ai_case/guardrails.py) and [tool authorization tests](STEELIX/01_Source_Code/Backend/tests/test_ai_b01_runtime.py) separate a report from the authority to act. |
| 03 | Department dependencies and hand-off loops | [Work plans](STEELIX/01_Source_Code/Backend/app/features/v4_task_plan/) track prerequisites and reject dependency cycles. [Assignment history](STEELIX/01_Source_Code/Backend/app/features/reassignment/) records transfers. |
| 04 | Field verification and anti-spoofing | [Evidence comparison](STEELIX/01_Source_Code/Backend/tests/test_d2_day3_evidence_comparison_and_disputes.py) and [department rules](STEELIX/01_Source_Code/Backend/app/features/v4_rubrics/) distinguish missing proof from a verified outcome. |
| 05 | Silent citizens and poor connectivity | [Offline drafts](STEELIX/01_Source_Code/Frontend/Web/src/features/offline-drafts/) retain the submission key across retries. [Consultation rounds](STEELIX/01_Source_Code/Backend/app/features/v4_consultation/) schedule reminders and record missing replies. |
| 06 | Recurring hotspots and possible root causes | [Incident analysis](STEELIX/01_Source_Code/Backend/app/features/v4_incidents/) groups reports of the same event. [Recurrence monitoring](STEELIX/01_Source_Code/Backend/app/features/v4_recurrence/) considers later reports on the same asset. |
| 07 | Reopening and escalating missed deadlines | [Dispute handling](STEELIX/01_Source_Code/Backend/app/services/v4_dispute_reopen.py) preserves the case reference. [Escalation logic](STEELIX/01_Source_Code/Backend/app/features/operations_intelligence/escalation.py) selects independent reviewers and calculates review deadlines. |

## Operations and integrations

Officers can [inspect task delegation and tool receipts](STEELIX/01_Source_Code/Frontend/Web/src/features/agent-operations/components/MultiAgentGraphView.tsx). [Operations intelligence](STEELIX/01_Source_Code/Backend/app/features/operations_intelligence/) flags provider failures, inactive queues and overdue approvals. Administrators can review incidents alongside employee configuration revisions, manage consent and retention, and audit actions. The [policy studio](STEELIX/01_Source_Code/Backend/app/features/v4_studio/) manages department settings.

LokSuno also provides [Open311](STEELIX/01_Source_Code/Backend/app/features/open311/), a [browser extension](STEELIX/01_Source_Code/Other_Files/hackfusion-grievance-platform/extension/), [voice services](STEELIX/01_Source_Code/Other_Files/hackfusion-grievance-platform/loksuno-voice/) and [n8n workflows](STEELIX/01_Source_Code/Other_Files/hackfusion-grievance-platform/n8n/workflows/). Optional providers and their credentials are listed in the [environment guide](STEELIX/06_Setup_Instructions/Environment_Configuration.md).

| Layer | Implementation |
|:--|:--|
| Web and mobile | React 19, TypeScript, Vite, Leaflet and Three.js on the web. Tauri 2 and Rust support the mobile shell and offline utilities. |
| Application and agents | Python 3.14, FastAPI, Pydantic, LangGraph and persistent workflow jobs. Backend checks enforce permissions, case ownership and policy. |
| Case memory | Historical retrieval uses past cases as supporting evidence. Incident grouping preserves a separate reference for each citizen. |
| Data and evidence | Supabase Auth and Storage, PostgreSQL with row-level security, PostGIS and vector search. [Migrations](STEELIX/01_Source_Code/Database/migrations/) define the schema. |
| Oversight | Officers inspect evidence and citizen responses. Sensitive cases require human review. AI cannot reject grievances or determine liability. Audit events and replay make consequential decisions traceable. |

## Evaluation files

[Source code](STEELIX/01_Source_Code/) · [Demo screenshots](STEELIX/03_Demo/Screenshots/) · [Sample data](STEELIX/04_Test_Cases/Sample_Test_Data/) · [Environment](STEELIX/06_Setup_Instructions/Environment_Configuration.md) · [Python requirements](STEELIX/06_Setup_Instructions/Requirements.txt)

The [HackFusion brief](STEELIX/01_Source_Code/Other_Files/hackfusion-grievance-platform/hackfusion%204%20PS%20.pdf) and [live update pack](STEELIX/01_Source_Code/Other_Files/hackfusion-grievance-platform/HackFusion_Policy_Updates/) use synthetic records. Use test accounts and approved sandbox destinations for demonstrations.

**Start here**  [STEELIX submission](STEELIX/) · [Source code](STEELIX/01_Source_Code/) · [Web frontend](STEELIX/01_Source_Code/Frontend/Web/) · [Mobile source](STEELIX/01_Source_Code/Frontend/Mobile/) · [Backend](STEELIX/01_Source_Code/Backend/)
