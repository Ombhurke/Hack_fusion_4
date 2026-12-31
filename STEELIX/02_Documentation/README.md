<div align="center">

# LokSuno

**Grievance redressal for Nanded district**
Team STEELIX · HackFusion 4.0

[Project overview](Project_Overview.pdf) · [Architecture](Architecture_Diagram.png) · [Test cases](../04_Test_Cases/Test_Cases.pdf) · [Presentation](../05_Presentation/Project_Presentation.pptx) · [Installation](../06_Setup_Instructions/Installation_Guide.md)

<img src="../01_Source_Code/Frontend/Web/public/images/landing/night.webp" width="790" alt="Illustration of Nanded at night from the LokSuno landing page">

</div>

> **“The road near the market is flooding again. The pipe was repaired last month.”**

A resident can describe that problem in Marathi, Hindi or English. LokSuno asks for missing details, checks the local rules and keeps one reference for the resident. The department can compare the report with earlier repairs, coordinate work across teams and review evidence before a decision.

### Try a policy change in two minutes

Run the [nine offline checks](../04_Test_Cases/check_examples.py) with the [quick start](../06_Setup_Instructions/Installation_Guide.md#offline-quick-start). No account or network service is needed after installing the dependencies. The same Nanded pothole, reported on **29 December 2026**, produces these decisions in the supplied policy snapshots.

| Version | Responsible team | Deadline | Details required |
|:--|:--|:--|:--|
| V1 | Public Works | 3 Jan 2027 | Standard report |
| V2 | Road Inspection | 2 Jan 2027 | Nearest landmark |
| V3 | Road Inspection | 31 Dec 2026 | Landmark and whether access is blocked |
| V4 | Road Inspection | 1 Jan 2027 | Both details and the number of days the issue has persisted |

Each deadline starts on the original submission date. Select `WATER-02` in the [sample data](../04_Test_Cases/Sample_Test_Data/policy_examples.json) to see why the same water complaint requires review in Kinwat. The [full policy run](../04_Test_Cases/Sample_Test_Data/policy_run.csv) covers 8,000 independent examples per update.

## Seven HackFusion extensions

Follow the [test walkthrough](../04_Test_Cases/Test_Cases.pdf) for the inputs, expected observations and implementation boundaries. Each link below goes to the source submitted for evaluation.

| # | Extension | What to inspect |
|:--:|:--|:--|
| 01 | Live policy and schema changes | [Snapshot validation, simulation and activation](../01_Source_Code/Backend/app/features/versioned_policy/) compare the active rules with the next import. A bad V3 leaves V2 in place. |
| 02 | Adversarial inputs and prompt injection | [Input checks](../01_Source_Code/Backend/app/features/ai_case/guardrails.py) and [tool authorization tests](../01_Source_Code/Backend/tests/test_ai_b01_runtime.py) separate a report from the authority to act. |
| 03 | Department dependencies and hand-off loops | [Work plans](../01_Source_Code/Backend/app/features/v4_task_plan/) track prerequisites and reject dependency cycles. [Assignment history](../01_Source_Code/Backend/app/features/reassignment/) records transfers. |
| 04 | Field verification and anti-spoofing | [Evidence comparison](../01_Source_Code/Backend/tests/test_d2_day3_evidence_comparison_and_disputes.py) and [department rules](../01_Source_Code/Backend/app/features/v4_rubrics/) distinguish missing proof from a verified outcome. |
| 05 | Silent citizens and poor connectivity | [Offline drafts](../01_Source_Code/Frontend/Web/src/features/offline-drafts/) retain the submission key across retries. [Consultation rounds](../01_Source_Code/Backend/app/features/v4_consultation/) schedule reminders and record missing replies. |
| 06 | Recurring hotspots and possible root causes | [Incident analysis](../01_Source_Code/Backend/app/features/v4_incidents/) groups reports of the same event. [Recurrence monitoring](../01_Source_Code/Backend/app/features/v4_recurrence/) considers later reports on the same asset. |
| 07 | Reopening and escalating missed deadlines | [Dispute handling](../01_Source_Code/Backend/app/services/v4_dispute_reopen.py) preserves the case reference. [Escalation logic](../01_Source_Code/Backend/app/features/operations_intelligence/escalation.py) selects independent reviewers and calculates review deadlines. |

## Follow a grievance

**Resident.** Use the [web portal](../01_Source_Code/Frontend/Web/src/features/citizen-portal/) or [mobile client](../01_Source_Code/Frontend/Mobile/). Sahayak supports conversational drafting and civic guidance. Residents can confirm a location, attach evidence, track a reference, send messages, request corrections, download a receipt and dispute a result.

**Department.** The [department assistant](../01_Source_Code/Backend/app/features/department_ai/) uses case history and department knowledge to help classify reports. Officers can review related incidents, prioritize by impact and urgency, assign work, examine deadline risk and inspect the event timeline in the workflow view.

**Field team.** [Contractor coordination](../01_Source_Code/Backend/app/features/contractor_automation/) covers scheduling, acknowledgement, reassignment and proof collection. Channel settings control email, WhatsApp and calls. A delivery receipt only records communication.

**Administration.** [Operations](../01_Source_Code/Backend/app/features/operations_intelligence/) surfaces waiting work, provider errors and pending decisions. Administrators manage staff access, department rules, consent, retention and audits. The [policy studio](../01_Source_Code/Backend/app/features/v4_studio/) controls department employee settings.

**Integration.** The platform also provides [Open311](../01_Source_Code/Backend/app/features/open311/), a [browser extension](../01_Source_Code/Other_Files/hackfusion-grievance-platform/extension/), [voice services](../01_Source_Code/Other_Files/hackfusion-grievance-platform/loksuno-voice/) and [n8n workflows](../01_Source_Code/Other_Files/hackfusion-grievance-platform/n8n/workflows/). Optional providers and their credentials are listed in the [environment guide](../06_Setup_Instructions/Environment_Configuration.md).

## How the system works

![LokSuno application architecture](Architecture_Diagram.png)

| Layer | Implementation |
|:--|:--|
| Web and mobile | React 19, TypeScript, Vite, Leaflet and Three.js on the web. Tauri 2 and Rust support the mobile shell and offline utilities. |
| Application and agents | Python 3.14, FastAPI, Pydantic, LangGraph and persistent workflow jobs. Backend checks enforce permissions, case ownership and policy. |
| Case memory | Historical retrieval uses past cases as supporting evidence. Incident grouping preserves a separate reference for each citizen. |
| Data and evidence | Supabase Auth and Storage, PostgreSQL with row-level security, PostGIS and vector search. [Migrations](../01_Source_Code/Database/migrations/) define the schema. |
| Oversight | Officers inspect evidence and citizen responses. Sensitive cases require human review. AI cannot reject grievances or determine liability. Audit events and replay make consequential decisions traceable. |

## Evaluation files

[Source code](../01_Source_Code/) · [Demo screenshots](../03_Demo/Screenshots/) · [Sample data](../04_Test_Cases/Sample_Test_Data/) · [Environment](../06_Setup_Instructions/Environment_Configuration.md) · [Python requirements](../06_Setup_Instructions/Requirements.txt)

The [HackFusion brief](../01_Source_Code/Other_Files/hackfusion-grievance-platform/hackfusion%204%20PS%20.pdf) and [live update pack](../01_Source_Code/Other_Files/hackfusion-grievance-platform/HackFusion_Policy_Updates/) use synthetic records. Use test accounts and approved sandbox destinations for demonstrations.
