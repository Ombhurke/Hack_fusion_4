<div align="center">

<a href="https://hack-fusion-4.vercel.app/"><img src="STEELIX/02_Documentation/readme/hero.jpg" width="100%" alt="LokSuno. Every complaint gets an owner, a deadline and a verified answer. 3D map of Hazur Sahib, Nanded, with grievance pins and the citizen location form."></a>

<br><br>

[![Open the live app](https://img.shields.io/badge/Open_the_live_app-1d5b79?style=for-the-badge&logo=vercel&logoColor=white)](https://hack-fusion-4.vercel.app/)
[![Check the API](https://img.shields.io/badge/Check_the_API-0b7a6f?style=for-the-badge&logo=render&logoColor=white)](https://loksuno-api.onrender.com/health)
[![View the presentation](https://img.shields.io/badge/View_the_presentation-a85a08?style=for-the-badge)](STEELIX/05_Presentation/Project_Presentation.pptx)

![React 19](https://img.shields.io/badge/React-19-20232a?logo=react)
![TypeScript 6](https://img.shields.io/badge/TypeScript-6-3178c6?logo=typescript&logoColor=white)
![FastAPI](https://img.shields.io/badge/FastAPI-Python_3.14-009688?logo=fastapi&logoColor=white)
![LangGraph](https://img.shields.io/badge/LangGraph-1.x-1c3c3c)
![PostgreSQL](https://img.shields.io/badge/PostgreSQL-PostGIS_+_pgvector-4169e1?logo=postgresql&logoColor=white)
![Three.js](https://img.shields.io/badge/Three.js-3D_maps-000000?logo=threedotjs)
![Tauri 2](https://img.shields.io/badge/Tauri-2_Android-24c8db?logo=tauri&logoColor=white)

[Overview](#project-overview) · [Product tour](#product-tour) · [Maps](#map-gallery) · [Architecture](#system-architecture) · [Workflow](#end-to-end-workflow) · [AI agents](#ai-agents)<br>
[Policy](#policy-engine) · [Data model](#data-model) · [Security](#security-and-responsible-ai) · [Run it](#run-it-locally) · [Deployment](#deployment) · [Tests](#testing)

</div>

## Live deployment

| Part | Link | Host |
|:--|:--|:--|
| **Frontend** | **https://hack-fusion-4.vercel.app/** | Vercel |
| **Backend API** | **https://loksuno-api.onrender.com** | Render, Docker, Singapore |
| **API health** | https://loksuno-api.onrender.com/health | Returns `{"status":"ok", ...}` |

> [!TIP]
> **Open the health link first.** The API is on Render's free plan and sleeps when idle, so the first request can take about a minute.

- **The API root shows `Not Found`.** That is expected. Endpoints live under `/api/v1`, and the `/docs` page is switched off in production.
- **No account needed:** [home](https://hack-fusion-4.vercel.app/), [services](https://hack-fusion-4.vercel.app/services) and [tracking](https://hack-fusion-4.vercel.app/track). Reporting needs a citizen account. The officer and admin portals need a staff account from the team.
- **Android:** ask Team STEELIX for the APK, then follow the [phone setup](STEELIX/06_Setup_Instructions/Installation_Guide.md#install-on-android).

## Project overview

**The problem.** A complaint often disappears after it is filed. The citizen cannot see who owns it, departments pass it around, and a case can be closed without anyone checking the repair.

**What LokSuno does.** It keeps one case reference from the first report to the citizen's own answer to "Is the problem resolved?". AI agents do the preparation and coordination. Fixed policy rules and human officers make the decisions.

| | In short |
|:--|:--|
| **Report** | Marathi, Hindi or English, by form, chat or voice, with photos and a map pin. Drafts survive a lost connection. |
| **Route** | A versioned policy picks the department, deadline, privacy level and required details. No model decides these. |
| **Investigate** | A department AI employee reads the case, finds similar incidents and proposes the next step. |
| **Approve** | Restricted actions wait for an officer. Sensitive cases always need human review. |
| **Dispatch** | An available worker in the right department gets the job by email, WhatsApp or phone. |
| **Verify** | Completion evidence is reviewed and then compared with the citizen's reply. |
| **Reopen** | "Not fixed" escalates the case under the same reference and keeps the original deadline. |
| **Watch** | Live 2D and 3D maps, taluka hotspots and an 18-stage execution record show what happened. |

<img src="STEELIX/02_Documentation/readme/portals.png" width="100%" alt="Three portals share one case. Citizen: report, add photos and a map pin, track and dispute. Officer: live maps, AI brief, approvals and replay. Administrator: configure AI employees, tool permissions, failures and audit.">

### The demo at a glance

<table>
<tr>
<td align="center" width="16%"><h3>16</h3>talukas of Nanded</td>
<td align="center" width="16%"><h3>20</h3>departments</td>
<td align="center" width="17%"><h3>30</h3>grievance types, 5 sensitive</td>
<td align="center" width="17%"><h3>4</h3>AI roles</td>
<td align="center" width="17%"><h3>4</h3>policy versions</td>
<td align="center" width="17%"><h3>24,000</h3>policy cases checked</td>
</tr>
</table>

All supplied records are synthetic. The 24,000 cases are 8,000 for each of the V2, V3 and V4 updates.

## Product tour

Select any image to open it full size.

### Citizen portal

<table><tr>
<td width="50%" valign="top"><a href="STEELIX/03_Demo/Screenshots/01-public-home.png"><img src="STEELIX/03_Demo/Screenshots/01-public-home.png" alt="LokSuno home page with a 3D model of Nanded"></a><br><b>Home</b><br>Start a report, ask Sahayak or check a reference.</td>
<td width="50%" valign="top"><a href="STEELIX/03_Demo/Screenshots/02-service-directory.png"><img src="STEELIX/03_Demo/Screenshots/02-service-directory.png" alt="Directory of civic services with working-day targets"></a><br><b>Services</b><br>Find the right service and its expected time.</td>
</tr></table>

<table><tr>
<td width="50%" valign="top"><a href="STEELIX/03_Demo/Screenshots/03-sahayak.png"><img src="STEELIX/03_Demo/Screenshots/03-sahayak.png" alt="Sahayak chat panel open beside the service directory"></a><br><b>Sahayak assistant</b><br>Help in Marathi, Hindi or English, with voice and attachments.</td>
<td width="50%" valign="top"><a href="STEELIX/03_Demo/Screenshots/04-citizen-sign-in.png"><img src="STEELIX/03_Demo/Screenshots/04-citizen-sign-in.png" alt="Citizen sign-in page"></a><br><b>Sign in</b><br>Email or Google sign-in through Supabase Auth.</td>
</tr></table>

### Officer workspace

<table><tr>
<td width="50%" valign="top"><a href="STEELIX/01_Source_Code/Other_Files/hackfusion-grievance-platform/docs/reports/operations-command-centre/03-lifecycle-and-replay.jpg"><img src="STEELIX/01_Source_Code/Other_Files/hackfusion-grievance-platform/docs/reports/operations-command-centre/03-lifecycle-and-replay.jpg" alt="A water leak on the 3D map with its nine-stage lifecycle and event list"></a><br><b>Lifecycle and replay</b><br>Nine stages for one case, with every recorded event.</td>
<td width="50%" valign="top"><a href="STEELIX/03_Demo/Screenshots/12-evidence-and-verification.png"><img src="STEELIX/03_Demo/Screenshots/12-evidence-and-verification.png" alt="Evidence tab with contractor photos of a repaired pipe"></a><br><b>Evidence and verification</b><br>Before and after photos with the review decision.</td>
</tr></table>

<table><tr>
<td width="50%" valign="top"><a href="STEELIX/01_Source_Code/Other_Files/hackfusion-grievance-platform/docs/reports/operations-command-centre/07-execution-explorer.jpg"><img src="STEELIX/01_Source_Code/Other_Files/hackfusion-grievance-platform/docs/reports/operations-command-centre/07-execution-explorer.jpg" alt="Execution Explorer with filters, activity timeline and recorded stages"></a><br><b>Execution Explorer</b><br>Search AI runs, tools, messages and approvals.</td>
<td width="50%" valign="top"><a href="STEELIX/01_Source_Code/Other_Files/hackfusion-grievance-platform/docs/reports/operations-command-centre/08-metrics.jpg"><img src="STEELIX/01_Source_Code/Other_Files/hackfusion-grievance-platform/docs/reports/operations-command-centre/08-metrics.jpg" alt="Metrics table with workflow success, response time and SLA figures"></a><br><b>Operational metrics</b><br>Each figure shows how many records it is based on.</td>
</tr></table>

### AI operations and administration

<a href="STEELIX/03_Demo/Screenshots/11-water-supply-live-office.png"><img src="STEELIX/03_Demo/Screenshots/11-water-supply-live-office.png" width="100%" alt="Live Office for the Water Supply Department with desks for intake, evidence, memory, contacts, communication and officer review"></a>

**Live Office.** A digital twin of one department. Each desk shows real records from the case database, so staff can see where work is waiting.

<table><tr>
<td width="50%" valign="top"><a href="STEELIX/01_Source_Code/Other_Files/hackfusion-grievance-platform/docs/reports/operations-command-centre/06-manager-agent.jpg"><img src="STEELIX/01_Source_Code/Other_Files/hackfusion-grievance-platform/docs/reports/operations-command-centre/06-manager-agent.jpg" alt="Manager Agent incident list and briefing"></a><br><b>Manager Agent</b><br>Finds overdue approvals and failures, then ranks what to handle first.</td>
<td width="50%" valign="top"><a href="STEELIX/03_Demo/Screenshots/07-department-ai-employee.png"><img src="STEELIX/03_Demo/Screenshots/07-department-ai-employee.png" alt="Capability and tool permission settings for the Public Works AI employee"></a><br><b>AI Studio</b><br>Choose what each department AI employee may do.</td>
</tr></table>

<table><tr>
<td width="50%" valign="top"><a href="STEELIX/03_Demo/Screenshots/09-department-directory.png"><img src="STEELIX/03_Demo/Screenshots/09-department-directory.png" alt="Department directory with configuration status"></a><br><b>Departments</b><br>Every department, its AI employee and its scope.</td>
<td width="50%" valign="top"><a href="STEELIX/01_Source_Code/Other_Files/hackfusion-grievance-platform/docs/reports/operations-command-centre/11-ai-employee-proposals.jpg"><img src="STEELIX/01_Source_Code/Other_Files/hackfusion-grievance-platform/docs/reports/operations-command-centre/11-ai-employee-proposals.jpg" alt="Systems view with data sources, AI employee health and a change proposal"></a><br><b>Systems and proposals</b><br>Data source health, AI employee status and change approvals.</td>
</tr></table>

<details>
<summary><b>More screens</b>: confirmed incidents, escalation and pauses, provider usage</summary>
<br>

<table><tr>
<td width="33%" valign="top"><a href="STEELIX/01_Source_Code/Other_Files/hackfusion-grievance-platform/docs/reports/operations-command-centre/09-confirmed-incident-group.jpg"><img src="STEELIX/01_Source_Code/Other_Files/hackfusion-grievance-platform/docs/reports/operations-command-centre/09-confirmed-incident-group.jpg" alt="Three linked cases selected on the 3D map"></a><br><b>Confirmed incident group</b><br>Several reports of one event, handled together.</td>
<td width="33%" valign="top"><a href="STEELIX/01_Source_Code/Other_Files/hackfusion-grievance-platform/docs/reports/operations-command-centre/10-escalation-packet-and-pauses.jpg"><img src="STEELIX/01_Source_Code/Other_Files/hackfusion-grievance-platform/docs/reports/operations-command-centre/10-escalation-packet-and-pauses.jpg" alt="Escalation packet beside communication channel controls"></a><br><b>Escalation and channel pauses</b><br>A review packet, and controls to pause a channel.</td>
<td width="33%" valign="top"><a href="STEELIX/01_Source_Code/Other_Files/hackfusion-grievance-platform/docs/reports/operations-command-centre/12-provider-usage.jpg"><img src="STEELIX/01_Source_Code/Other_Files/hackfusion-grievance-platform/docs/reports/operations-command-centre/12-provider-usage.jpg" alt="Provider usage and cost panel"></a><br><b>Provider usage</b><br>Calls and messages by provider.</td>
</tr></table>

</details>

## Map gallery

The officer's **Operations Center** has six map views, and citizens get their own pin map. Boundaries, streets and buildings come from real map data.

<img src="STEELIX/02_Documentation/readme/maps.jpg" width="100%" alt="Five LokSuno maps: Nanded city and the Godavari, Hazur Sahib, district hotspots, SGGS Institute and taluka pins">

### District hotspots

Each taluka is coloured by the weight of its open cases.

<img src="STEELIX/03_Demo/Screenshots/16-map-district-hotspots.jpg" width="100%" alt="Hotspot map of Nanded district. Nanded taluka is red with 14 active cases, neighbouring talukas are yellow and green.">

| Nanded taluka, live pins | Hotspots on satellite imagery |
|:--:|:--:|
| <img src="STEELIX/03_Demo/Screenshots/15-map-nanded-taluka-pins.jpg" alt="Street map of Nanded taluka with grievance pins coloured by priority"> | <img src="STEELIX/03_Demo/Screenshots/17-map-hotspots-satellite.jpg" alt="Satellite view of the taluka hotspot map"> |
| Pins are coloured by priority. A dashed pin means the position is approximate. | The same hotspot data on Esri imagery. |

### 3D city maps

| Hazur Sahib | SGGS Institute, Vishnupuri |
|:--:|:--:|
| <img src="STEELIX/03_Demo/Screenshots/18-map-3d-hazur-sahib.jpg" alt="3D map of Takht Sachkhand Sri Hazur Sahib and nearby streets with grievance pins"> | <img src="STEELIX/03_Demo/Screenshots/19-map-3d-sggs-institute.jpg" alt="3D map of the SGGS Institute campus and highway with grievance pins and a cluster of two"> |

**Nanded city and the Godavari**

<img src="STEELIX/03_Demo/Screenshots/20-map-3d-nanded-city.jpg" width="100%" alt="3D map of Nanded city beside the Godavari river with grievance pins and hospital labels">

### Citizen and case views

| The citizen confirms the exact place | An officer opens that place in 3D |
|:--:|:--:|
| <img src="STEELIX/03_Demo/Screenshots/21-map-citizen-location-pin.jpg" alt="Citizen location form with a pin on an OpenStreetMap view of Nanded"> | <img src="STEELIX/01_Source_Code/Other_Files/hackfusion-grievance-platform/docs/reports/operations-command-centre/15-tapped-place-on-officer-map.jpg" alt="Close 3D view of one grievance with its status, department and deadline"> |

<details>
<summary><b>More map views</b>: communication routes, 2D fallback, water leak close-up</summary>
<br>

| Communication routes | 2D view for devices without WebGL |
|:--:|:--:|
| <img src="STEELIX/01_Source_Code/Other_Files/hackfusion-grievance-platform/docs/reports/operations-command-centre/04-fullscreen-communications.jpg" alt="3D map with lines between departments and cases"> | <img src="STEELIX/01_Source_Code/Other_Files/hackfusion-grievance-platform/docs/reports/operations-command-centre/05-2d-fallback.jpg" alt="Flat 2D version of the SGGS map"> |

<img src="STEELIX/01_Source_Code/Other_Files/hackfusion-grievance-platform/docs/reports/operations-command-centre/02-water-leak-deep-dive.jpg" width="100%" alt="Close 3D view of a water leak with its contractor and work order">

</details>

> The map screenshots use synthetic cases. Images 15 to 21 and the banner maps were taken from the real interface running locally with a mock API. Their complaint text comes from the supplied HackFusion dataset, and the pin positions were generated for the demo.

### How the maps work

```mermaid
%%{init: {'theme':'base','themeVariables':{'primaryColor':'#e4f0fb','primaryBorderColor':'#1d5b79','primaryTextColor':'#0d2233','lineColor':'#4d86a3','secondaryColor':'#dff3ef','tertiaryColor':'#f0f8ff','clusterBkg':'#f0f8ff','clusterBorder':'#a9cbe0','titleColor':'#0d2233','edgeLabelBackground':'#ffffff','fontFamily':'Inter, Segoe UI, sans-serif','actorBkg':'#1d5b79','actorTextColor':'#ffffff','actorBorder':'#0d2233','actorLineColor':'#7fa9c0','signalColor':'#4d86a3','signalTextColor':'#4d86a3','labelBoxBkgColor':'#e4f0fb','labelTextColor':'#0d2233','sequenceNumberColor':'#ffffff','loopTextColor':'#4d86a3','noteBkgColor':'#fff3dc','noteTextColor':'#0d2233'}}}%%
flowchart LR
    A["Citizen taps the map,<br/>uses GPS or searches"] --> B["Citizen confirms the pin"]
    B --> C[("PostGIS point<br/>+ how it was chosen")]
    C --> D{"Sensitive or<br/>identity hidden?"}
    D -- Yes --> E["No coordinates sent"]
    D -- No --> F["Operations API<br/>scoped to the officer"]
    F --> G["Leaflet<br/>taluka pins, hotspots"]
    F --> H["Three.js<br/>3D city maps"]
    H -. no WebGL .-> I["2D SVG map"]
    classDef cit fill:#1d5b79,stroke:#0d2233,color:#fff
    classDef ai fill:#0b7a6f,stroke:#06463f,color:#fff
    classDef off fill:#a85a08,stroke:#6b3904,color:#fff
    classDef fld fill:#7a3fa0,stroke:#4d2468,color:#fff
    classDef dat fill:#0d2233,stroke:#4d86a3,color:#fff
    classDef bad fill:#a3202c,stroke:#6b111a,color:#fff
    class A,B cit
    class C dat
    class D off
    class E bad
    class F ai
    class G,H,I cit
```

- **Live updates.** The Operations Center polls every 4 seconds and slows down after failures. It labels the data live, delayed or stale.
- **Hotspot score.** Critical counts 4, high 3, medium 2 and low 1, plus 1 if the case is overdue. Each taluka is compared with the highest score. Two critical cases always make a hotspot. See [talukaHotspot.ts](STEELIX/01_Source_Code/Frontend/Web/src/features/officer-portal/operations/talukaHotspot.ts).
- **Exact matching.** A point-in-polygon test against [16 taluka boundaries](STEELIX/01_Source_Code/Other_Files/hackfusion-grievance-platform/data/geospatial/) decides which taluka a pin belongs to.
- **Citizen map tools.** Clusters, a heatmap, taluka boundaries, area drawing and radius search from 250 m to 5 km.
- **Honest pins.** A case with only an area name is listed beside the 3D map instead of being given a made-up position.

## System architecture

<img src="STEELIX/02_Documentation/readme/architecture.png" width="100%" alt="Five layers. Clients: web, Android and integrations. API: access, policy engine, case services and operations. AI agents: Sahayak, Copilot, AI Employee and Manager Agent. Data and jobs: PostgreSQL, private storage and workflow worker. Providers: AI model, messages, voice and tracing.">

### How requests move

Diagram colours: blue for people and clients, green for AI, orange for control and review, purple for fieldwork and outside services, navy for data, red for stopped.

```mermaid
%%{init: {'theme':'base','themeVariables':{'primaryColor':'#e4f0fb','primaryBorderColor':'#1d5b79','primaryTextColor':'#0d2233','lineColor':'#4d86a3','secondaryColor':'#dff3ef','tertiaryColor':'#f0f8ff','clusterBkg':'#f0f8ff','clusterBorder':'#a9cbe0','titleColor':'#0d2233','edgeLabelBackground':'#ffffff','fontFamily':'Inter, Segoe UI, sans-serif','actorBkg':'#1d5b79','actorTextColor':'#ffffff','actorBorder':'#0d2233','actorLineColor':'#7fa9c0','signalColor':'#4d86a3','signalTextColor':'#4d86a3','labelBoxBkgColor':'#e4f0fb','labelTextColor':'#0d2233','sequenceNumberColor':'#ffffff','loopTextColor':'#4d86a3','noteBkgColor':'#fff3dc','noteTextColor':'#0d2233'}}}%%
flowchart TB
    subgraph CL["Clients"]
        W["Web app<br/>React 19 · Vercel"]
        M["Android app<br/>Tauri 2 · Rust"]
        X["Browser extension<br/>Open311 clients"]
    end

    subgraph API["FastAPI backend on Render"]
        G["Auth, role, ownership and jurisdiction checks"]
        P["Policy engine<br/>V1 to V4"]
        S["Case services<br/>intake, SLA, evidence, disputes"]
        O["Operations intelligence<br/>incidents, metrics, replay"]
    end

    subgraph AG["AI agents on LangGraph and backend tools"]
        A1["Sahayak"]
        A2["Investigation Copilot"]
        A3["Department AI Employee"]
        A4["Manager Agent"]
    end

    subgraph DATA["Data and background work"]
        D1[("Supabase PostgreSQL + RLS<br/>PostGIS · pgvector")]
        D3["Supabase Auth and<br/>private evidence storage"]
        K["Workflow worker<br/>leases, retries, checkpoints"]
    end

    subgraph EX["External services, optional"]
        E1["LLM provider<br/>Gemini by default"]
        E2["Gmail · Meta WhatsApp<br/>Twilio · ElevenLabs · n8n"]
        E4["Langfuse · LangSmith<br/>Arize"]
    end

    W & M & X -->|HTTPS + JWT| G
    G --> P & S & O
    S --> A1 & A2
    P --> A3
    O --> A4
    A1 & A2 & A3 & A4 --> D1
    S --> D3
    D1 <-->|jobs| K
    K --> E2
    AG --> E1
    AG -.->|redacted traces| E4
    classDef cit fill:#1d5b79,stroke:#0d2233,color:#fff
    classDef ai fill:#0b7a6f,stroke:#06463f,color:#fff
    classDef off fill:#a85a08,stroke:#6b3904,color:#fff
    classDef fld fill:#7a3fa0,stroke:#4d2468,color:#fff
    classDef dat fill:#0d2233,stroke:#4d86a3,color:#fff
    classDef bad fill:#a3202c,stroke:#6b111a,color:#fff
    class W,M,X cit
    class G,P,S,O off
    class A1,A2,A3,A4 ai
    class D1,D3,K dat
    class E1,E2,E4 fld
```

### What each layer is responsible for

- **Clients** show state and collect input. Hiding a button is never the security check.
- **API** validates every request, then checks role, case ownership and jurisdiction on the server.
- **Policy engine** is plain, deterministic code. It makes no model calls and never guesses a department.
- **Agents** read, summarise and propose. They act only through permitted backend tools.
- **Worker** runs long jobs outside the request. It claims them with `SKIP LOCKED` leases, retries failures and resumes from checkpoints.
- **PostgreSQL** is the source of truth. Row-level security applies even if application code has a bug.

<details>
<summary><b>Full agent and fieldwork diagram</b></summary>
<br>

![How a grievance moves between the three portals, the agents, field workers and the citizen](STEELIX/02_Documentation/Architecture_Diagram.png)

</details>

## End-to-end workflow

<img src="STEELIX/02_Documentation/readme/journey.png" width="100%" alt="Eight steps in four lanes. Citizen reports. Policy and AI route and investigate. Officer approves. Field worker repairs and proves. Officer reviews. Citizen confirms.">

### Who talks to whom

```mermaid
%%{init: {'theme':'base','themeVariables':{'primaryColor':'#e4f0fb','primaryBorderColor':'#1d5b79','primaryTextColor':'#0d2233','lineColor':'#4d86a3','secondaryColor':'#dff3ef','tertiaryColor':'#f0f8ff','clusterBkg':'#f0f8ff','clusterBorder':'#a9cbe0','titleColor':'#0d2233','edgeLabelBackground':'#ffffff','fontFamily':'Inter, Segoe UI, sans-serif','actorBkg':'#1d5b79','actorTextColor':'#ffffff','actorBorder':'#0d2233','actorLineColor':'#7fa9c0','signalColor':'#4d86a3','signalTextColor':'#4d86a3','labelBoxBkgColor':'#e4f0fb','labelTextColor':'#0d2233','sequenceNumberColor':'#ffffff','loopTextColor':'#4d86a3','noteBkgColor':'#fff3dc','noteTextColor':'#0d2233'}}}%%
sequenceDiagram
    autonumber
    participant C as Citizen
    participant S as Sahayak and form
    participant A as API and policy
    participant E as Department AI Employee
    participant O as Officer
    participant F as Field worker

    C->>S: Describes the problem, adds photo and pin
    S-->>C: Asks for missing facts, shows a draft
    C->>A: Confirms and submits
    A-->>C: Tracking reference
    A->>A: Policy sets department, deadline and privacy
    A->>E: Queues a durable job
    E->>E: Reads the case, finds similar incidents
    E->>O: Proposes an action with evidence
    O->>A: Approves, declines or asks for more
    A->>F: Assignment by email, WhatsApp or phone
    F-->>A: Accepts, then submits completion evidence
    O->>A: Reviews the evidence
    A->>C: Is the problem resolved?
    alt Yes
        C->>A: Confirmed, closure rules are checked
    else No
        C->>A: Disputed, escalated under the same reference
    else Unsure or no reply
        A->>O: Officer review or a permitted reminder
    end
```

### Nine stages in the 3D workflow view

| # | Stage | What is recorded |
|:-:|:--|:--|
| 1 | Analyze grievance | The AI employee's run and tool calls |
| 2 | Select contractor | Eligible worker and assignment |
| 3 | Automated contractor message | Email, WhatsApp and phone attempts |
| 4 | Contractor acceptance | Accepted, declined or timed out |
| 5 | Citizen assignment notification | Message that someone is assigned |
| 6 | Work execution | Start and progress |
| 7 | Evidence submission | Completion photos and report |
| 8 | Evidence approval | Recorded officer or agent decision |
| 9 | Resolution notification | Completion message to the citizen |

A stage lights up only when a matching event exists. [Event mapping](STEELIX/01_Source_Code/Frontend/Web/src/features/officer-portal/agenticEventMapper.ts)

### Case status

```mermaid
%%{init: {'theme':'base','themeVariables':{'primaryColor':'#e4f0fb','primaryBorderColor':'#1d5b79','primaryTextColor':'#0d2233','lineColor':'#4d86a3','secondaryColor':'#dff3ef','tertiaryColor':'#f0f8ff','clusterBkg':'#f0f8ff','clusterBorder':'#a9cbe0','titleColor':'#0d2233','edgeLabelBackground':'#ffffff','fontFamily':'Inter, Segoe UI, sans-serif','actorBkg':'#1d5b79','actorTextColor':'#ffffff','actorBorder':'#0d2233','actorLineColor':'#7fa9c0','signalColor':'#4d86a3','signalTextColor':'#4d86a3','labelBoxBkgColor':'#e4f0fb','labelTextColor':'#0d2233','sequenceNumberColor':'#ffffff','loopTextColor':'#4d86a3','noteBkgColor':'#fff3dc','noteTextColor':'#0d2233'}}}%%
stateDiagram-v2
    [*] --> SUBMITTED
    SUBMITTED --> TRIAGE_PENDING
    SUBMITTED --> ASSIGNED
    TRIAGE_PENDING --> NEEDS_CLARIFICATION
    TRIAGE_PENDING --> ASSIGNED
    NEEDS_CLARIFICATION --> TRIAGE_PENDING
    NEEDS_CLARIFICATION --> ASSIGNED
    NEEDS_CLARIFICATION --> CLOSED
    ASSIGNED --> IN_PROGRESS
    ASSIGNED --> NEEDS_CLARIFICATION
    IN_PROGRESS --> NEEDS_CLARIFICATION
    IN_PROGRESS --> RESOLUTION_PENDING_REVIEW
    IN_PROGRESS --> RESOLVED
    RESOLUTION_PENDING_REVIEW --> IN_PROGRESS
    RESOLUTION_PENDING_REVIEW --> RESOLVED
    RESOLUTION_PENDING_REVIEW --> CLOSED
    RESOLVED --> REOPENED
    RESOLVED --> CLOSED
    REOPENED --> IN_PROGRESS
    REOPENED --> RESOLUTION_PENDING_REVIEW
    REOPENED --> RESOLVED
    CLOSED --> [*]
```

The server rejects any other move. Clarification, review, resolution, reopening and closure all need a written reason. [Transition rules](STEELIX/01_Source_Code/Backend/app/features/status_transitions/schemas.py)

### What the citizen's answer changes

| Answer | Next step |
|:--|:--|
| **Yes** | Record the confirmation and check closure rules. Protected cases still go to an officer. |
| **No** | Escalate the dispute and set a review deadline. The original service deadline stays. |
| **Unsure** | An officer reviews the evidence. |
| **Star rating only, or silence** | Confirmation stays pending. A rating alone never proves a repair. |

Escalation has two levels. A colleague who has not handled the case reviews it first, within 24 hours by default. An administrator is next, within 12 hours. [Escalation logic](STEELIX/01_Source_Code/Backend/app/features/operations_intelligence/escalation.py)

### Before a case can close

Closure is decided by an ordered set of rules, not by a model. The first rule that fails holds the case or sends it to a person.

```mermaid
%%{init: {'theme':'base','themeVariables':{'primaryColor':'#e4f0fb','primaryBorderColor':'#1d5b79','primaryTextColor':'#0d2233','lineColor':'#4d86a3','secondaryColor':'#dff3ef','tertiaryColor':'#f0f8ff','clusterBkg':'#f0f8ff','clusterBorder':'#a9cbe0','titleColor':'#0d2233','edgeLabelBackground':'#ffffff','fontFamily':'Inter, Segoe UI, sans-serif','actorBkg':'#1d5b79','actorTextColor':'#ffffff','actorBorder':'#0d2233','actorLineColor':'#7fa9c0','signalColor':'#4d86a3','signalTextColor':'#4d86a3','labelBoxBkgColor':'#e4f0fb','labelTextColor':'#0d2233','sequenceNumberColor':'#ffffff','loopTextColor':'#4d86a3','noteBkgColor':'#fff3dc','noteTextColor':'#0d2233'}}}%%
flowchart LR
    S(["Completion claimed"]) --> R0
    subgraph RULES["Checked in this order"]
        direction LR
        R0["1. Scope"] --> R1["2. Risk"] --> R2["3. Owner"] --> R3["4. Proof"]
        R3 --> R4["5. Dissent"] --> R5["6. Citizen<br/>window"] --> R6["7. Review"]
    end
    R6 -->|all pass| C(["Eligible to resolve"])
    RULES -->|any check fails| H["Hold or human review"]
    classDef cit fill:#1d5b79,stroke:#0d2233,color:#fff
    classDef ai fill:#0b7a6f,stroke:#06463f,color:#fff
    classDef off fill:#a85a08,stroke:#6b3904,color:#fff
    classDef fld fill:#7a3fa0,stroke:#4d2468,color:#fff
    classDef dat fill:#0d2233,stroke:#4d86a3,color:#fff
    classDef bad fill:#a3202c,stroke:#6b111a,color:#fff
    class S cit
    class R0,R1,R2,R3,R4,R5,R6 off
    class C ai
    class H bad
```

| Check | The case is held when |
|:--|:--|
| **Scope** | The category, authority or case version no longer matches |
| **Risk** | The case is urgent, sensitive or identity hidden |
| **Owner** | Nobody owns the case or a required task |
| **Proof** | Physical work has no accepted evidence, or a required task is open |
| **Dissent** | Someone says the problem is only partly fixed or not fixed |
| **Citizen window** | The time to answer has not ended |
| **Review** | A required independent review is missing or out of date |

[Decision rules](STEELIX/01_Source_Code/Backend/app/features/v4_decisions/rules.py)

## AI agents

| Agent | Works for | What it does | What it cannot do |
|:--|:--|:--|:--|
| [**Sahayak**](STEELIX/01_Source_Code/Backend/app/features/ai_support/) | Citizen | Guides the report in three languages by text or voice, fills a draft, explains services | Submit without the citizen's confirmation |
| [**Investigation Copilot**](STEELIX/01_Source_Code/Backend/app/features/ai_case/copilot_service.py) | Officer | Turns the timeline and procedures into a checklist and a draft reply | Send the reply itself |
| [**Department AI Employee**](STEELIX/01_Source_Code/Backend/app/features/department_ai/) | Department | Runs permitted tools, finds similar cases, proposes status, assignment and outreach | Take a restricted action without approval |
| [**Manager Agent**](STEELIX/01_Source_Code/Backend/app/features/operations_intelligence/manager_agent.py) | Administrator | Finds stalled jobs and provider failures, proposes AI employee settings | Decide a citizen's case |

### Inside the agent graphs

```mermaid
%%{init: {'theme':'base','themeVariables':{'primaryColor':'#e4f0fb','primaryBorderColor':'#1d5b79','primaryTextColor':'#0d2233','lineColor':'#4d86a3','secondaryColor':'#dff3ef','tertiaryColor':'#f0f8ff','clusterBkg':'#f0f8ff','clusterBorder':'#a9cbe0','titleColor':'#0d2233','edgeLabelBackground':'#ffffff','fontFamily':'Inter, Segoe UI, sans-serif','actorBkg':'#1d5b79','actorTextColor':'#ffffff','actorBorder':'#0d2233','actorLineColor':'#7fa9c0','signalColor':'#4d86a3','signalTextColor':'#4d86a3','labelBoxBkgColor':'#e4f0fb','labelTextColor':'#0d2233','sequenceNumberColor':'#ffffff','loopTextColor':'#4d86a3','noteBkgColor':'#fff3dc','noteTextColor':'#0d2233'}}}%%
flowchart LR
    subgraph SA["Sahayak · one turn"]
        direction LR
        s1["safety_gate"] -->|safe| s2["prepare_context"] --> s3["agent_model"]
        s3 -->|tools| s4["execute_tools"] --> s5["compose_and_guide"]
        s3 -->|no tools| s5
        s5 --> s6["commit_turn"]
        s1 -->|emergency or injection| s6
    end
    classDef cit fill:#1d5b79,stroke:#0d2233,color:#fff
    classDef ai fill:#0b7a6f,stroke:#06463f,color:#fff
    classDef off fill:#a85a08,stroke:#6b3904,color:#fff
    classDef fld fill:#7a3fa0,stroke:#4d2468,color:#fff
    classDef dat fill:#0d2233,stroke:#4d86a3,color:#fff
    classDef bad fill:#a3202c,stroke:#6b111a,color:#fff
    class s1 off
    class s2,s3,s4,s5 ai
    class s6 dat
```

```mermaid
%%{init: {'theme':'base','themeVariables':{'primaryColor':'#e4f0fb','primaryBorderColor':'#1d5b79','primaryTextColor':'#0d2233','lineColor':'#4d86a3','secondaryColor':'#dff3ef','tertiaryColor':'#f0f8ff','clusterBkg':'#f0f8ff','clusterBorder':'#a9cbe0','titleColor':'#0d2233','edgeLabelBackground':'#ffffff','fontFamily':'Inter, Segoe UI, sans-serif','actorBkg':'#1d5b79','actorTextColor':'#ffffff','actorBorder':'#0d2233','actorLineColor':'#7fa9c0','signalColor':'#4d86a3','signalTextColor':'#4d86a3','labelBoxBkgColor':'#e4f0fb','labelTextColor':'#0d2233','sequenceNumberColor':'#ffffff','loopTextColor':'#4d86a3','noteBkgColor':'#fff3dc','noteTextColor':'#0d2233'}}}%%
flowchart LR
    subgraph DE["Department AI Employee · one run"]
        direction LR
        d1["call_model"] -->|tool request| d2["execute_tools"]
        d2 -->|result| d1
        d1 -->|done| d3["Proposal"]
        d3 --> d4{"Policy gate"}
        d4 -->|restricted| d5["Officer approval"]
        d4 -->|permitted| d6["Execute and audit"]
        d5 -->|approved| d6
    end
    classDef cit fill:#1d5b79,stroke:#0d2233,color:#fff
    classDef ai fill:#0b7a6f,stroke:#06463f,color:#fff
    classDef off fill:#a85a08,stroke:#6b3904,color:#fff
    classDef fld fill:#7a3fa0,stroke:#4d2468,color:#fff
    classDef dat fill:#0d2233,stroke:#4d86a3,color:#fff
    classDef bad fill:#a3202c,stroke:#6b111a,color:#fff
    class d1,d2,d3 ai
    class d4,d5 off
    class d6 dat
```

- **Pinned configuration.** A run keeps the published employee version it started with.
- **Durable checkpoints.** A restarted worker resumes the run instead of repeating it.
- **Bound approvals.** An approval covers one exact action on one case version. It expires after 36 hours, and new evidence can invalidate it sooner.
- **Prompt injection checks.** Complaint text is treated as evidence. It never gains authority to act.
- **Dependency plans.** Work across departments forms a graph. Independent tasks run in parallel, and [cycles are rejected](STEELIX/01_Source_Code/Other_Files/hackfusion-grievance-platform/contracts/v4/c2_cases_and_tasks.py).

### Life of an approval

```mermaid
%%{init: {'theme':'base','themeVariables':{'primaryColor':'#e4f0fb','primaryBorderColor':'#1d5b79','primaryTextColor':'#0d2233','lineColor':'#4d86a3','secondaryColor':'#dff3ef','tertiaryColor':'#f0f8ff','clusterBkg':'#f0f8ff','clusterBorder':'#a9cbe0','titleColor':'#0d2233','edgeLabelBackground':'#ffffff','fontFamily':'Inter, Segoe UI, sans-serif','actorBkg':'#1d5b79','actorTextColor':'#ffffff','actorBorder':'#0d2233','actorLineColor':'#7fa9c0','signalColor':'#4d86a3','signalTextColor':'#4d86a3','labelBoxBkgColor':'#e4f0fb','labelTextColor':'#0d2233','sequenceNumberColor':'#ffffff','loopTextColor':'#4d86a3','noteBkgColor':'#fff3dc','noteTextColor':'#0d2233'}}}%%
stateDiagram-v2
    direction LR
    [*] --> PENDING: agent proposes
    PENDING --> APPROVED: officer agrees
    PENDING --> REJECTED: officer declines
    PENDING --> EXPIRED: 36 hours or case changed
    APPROVED --> EXECUTED: action confirmed
    APPROVED --> FAILED: action failed
```

## Policy engine

The same Nanded pothole, reported on **29 December 2026**, gives a different result under each policy version.

| Version | Responsible team | Deadline | Details required |
|:-:|:--|:--|:--|
| V1 | Public Works | 3 Jan 2027 | Standard report |
| V2 | Road Inspection | 2 Jan 2027 | Nearest landmark |
| V3 | Road Inspection | 31 Dec 2026 | Landmark, and whether access is blocked |
| V4 | Road Inspection | 1 Jan 2027 | Both details, and how many days it has lasted |

### How a policy update goes live

```mermaid
%%{init: {'theme':'base','themeVariables':{'primaryColor':'#e4f0fb','primaryBorderColor':'#1d5b79','primaryTextColor':'#0d2233','lineColor':'#4d86a3','secondaryColor':'#dff3ef','tertiaryColor':'#f0f8ff','clusterBkg':'#f0f8ff','clusterBorder':'#a9cbe0','titleColor':'#0d2233','edgeLabelBackground':'#ffffff','fontFamily':'Inter, Segoe UI, sans-serif','actorBkg':'#1d5b79','actorTextColor':'#ffffff','actorBorder':'#0d2233','actorLineColor':'#7fa9c0','signalColor':'#4d86a3','signalTextColor':'#4d86a3','labelBoxBkgColor':'#e4f0fb','labelTextColor':'#0d2233','sequenceNumberColor':'#ffffff','loopTextColor':'#4d86a3','noteBkgColor':'#fff3dc','noteTextColor':'#0d2233'}}}%%
flowchart LR
    A["Stage<br/>new policy"] --> B{"Valid?"}
    B -->|yes| C["Compare with<br/>active version"] --> D["Simulate<br/>impact"] --> E{"Active version<br/>unchanged?"}
    E -->|yes| F["Activate"]
    B -->|no| X["Reject.<br/>Active version stays"]
    E -->|no| X
    classDef cit fill:#1d5b79,stroke:#0d2233,color:#fff
    classDef ai fill:#0b7a6f,stroke:#06463f,color:#fff
    classDef off fill:#a85a08,stroke:#6b3904,color:#fff
    classDef fld fill:#7a3fa0,stroke:#4d2468,color:#fff
    classDef dat fill:#0d2233,stroke:#4d86a3,color:#fff
    classDef bad fill:#a3202c,stroke:#6b111a,color:#fff
    class A,C,D cit
    class B,E off
    class F ai
    class X bad
```

A bad V3 import leaves V2 running. [Policy source](STEELIX/01_Source_Code/Backend/app/features/versioned_policy/)

## Communication

```mermaid
%%{init: {'theme':'base','themeVariables':{'primaryColor':'#e4f0fb','primaryBorderColor':'#1d5b79','primaryTextColor':'#0d2233','lineColor':'#4d86a3','secondaryColor':'#dff3ef','tertiaryColor':'#f0f8ff','clusterBkg':'#f0f8ff','clusterBorder':'#a9cbe0','titleColor':'#0d2233','edgeLabelBackground':'#ffffff','fontFamily':'Inter, Segoe UI, sans-serif','actorBkg':'#1d5b79','actorTextColor':'#ffffff','actorBorder':'#0d2233','actorLineColor':'#7fa9c0','signalColor':'#4d86a3','signalTextColor':'#4d86a3','labelBoxBkgColor':'#e4f0fb','labelTextColor':'#0d2233','sequenceNumberColor':'#ffffff','loopTextColor':'#4d86a3','noteBkgColor':'#fff3dc','noteTextColor':'#0d2233'}}}%%
flowchart LR
    P["Proposed<br/>message"] --> Q{"Recipient, consent<br/>and case version OK?"}
    Q -->|no| N["Blocked and<br/>recorded"]
    Q -->|yes| R{"Approval<br/>needed?"}
    R -->|yes| O["Officer<br/>approves"] --> T
    R -->|no| T[("Outbox")]
    T --> E["Email"] & W["WhatsApp"] & V["Voice"]
    E & W & V --> Y{"Reply"}
    Y -->|first valid| Z["Update case,<br/>cancel other reminders"]
    Y -->|conflicting| U["Officer<br/>review"]
    classDef cit fill:#1d5b79,stroke:#0d2233,color:#fff
    classDef ai fill:#0b7a6f,stroke:#06463f,color:#fff
    classDef off fill:#a85a08,stroke:#6b3904,color:#fff
    classDef fld fill:#7a3fa0,stroke:#4d2468,color:#fff
    classDef dat fill:#0d2233,stroke:#4d86a3,color:#fff
    classDef bad fill:#a3202c,stroke:#6b111a,color:#fff
    class P ai
    class Q,R,Y,O,U off
    class T dat
    class E,W,V fld
    class N bad
    class Z cit
```

| Channel | Used for |
|:--|:--|
| **Email** | Incoming department mail becomes case material. Outgoing mail carries assignments and updates. |
| **Meta WhatsApp** | Workers accept or decline. Citizens receive tracking and receipt links. |
| **Voice**, Twilio and ElevenLabs | Clarifies details, follows up on acceptance and asks if service is back. |

- Every message checks the recipient, consent, case version and channel settings first.
- The first valid answer cancels reminders on the other channel. Conflicting answers go to review.
- A delivery receipt or an unanswered call never counts as proof of repair.
- **All outbound channels are off by default**, and the Render blueprint keeps them off.

## Data model

The schema has 98 numbered SQL migrations with row-level security. This is the core around one grievance.

```mermaid
%%{init: {'theme':'base','themeVariables':{'primaryColor':'#e4f0fb','primaryBorderColor':'#1d5b79','primaryTextColor':'#0d2233','lineColor':'#4d86a3','secondaryColor':'#dff3ef','tertiaryColor':'#f0f8ff','clusterBkg':'#f0f8ff','clusterBorder':'#a9cbe0','titleColor':'#0d2233','edgeLabelBackground':'#ffffff','fontFamily':'Inter, Segoe UI, sans-serif','actorBkg':'#1d5b79','actorTextColor':'#ffffff','actorBorder':'#0d2233','actorLineColor':'#7fa9c0','signalColor':'#4d86a3','signalTextColor':'#4d86a3','labelBoxBkgColor':'#e4f0fb','labelTextColor':'#0d2233','sequenceNumberColor':'#ffffff','loopTextColor':'#4d86a3','noteBkgColor':'#fff3dc','noteTextColor':'#0d2233'}}}%%
flowchart LR
    subgraph WHO["Who and where"]
        U["user_profiles"]
        DP["departments"]
        J["jurisdictions"]
        K["category_master"]
    end
    subgraph ONE["One case"]
        GR[("grievances")]
    end
    subgraph REC["Case records"]
        L["grievance_locations<br/>one protected point"]
        AT["grievance_attachments"]
        ST["grievance_status_history"]
        DI["grievance_disputes"]
        AU["audit_events"]
    end
    subgraph WORK["Work"]
        WJ["workflow_jobs"]
        AP["ai_action_approvals"]
        WO["work_orders"]
        FC["field_contacts"]
    end
    subgraph SHARE["Shared events"]
        IL["incident_grievance_links"]
        IN["incidents"]
    end
    K --> DP
    U & DP & J & K --> GR
    GR --> L & AT & ST & DI & AU
    GR --> WJ & AP & WO & IL
    FC --> WO
    IN --> IL
    classDef cit fill:#1d5b79,stroke:#0d2233,color:#fff
    classDef ai fill:#0b7a6f,stroke:#06463f,color:#fff
    classDef off fill:#a85a08,stroke:#6b3904,color:#fff
    classDef fld fill:#7a3fa0,stroke:#4d2468,color:#fff
    classDef dat fill:#0d2233,stroke:#4d86a3,color:#fff
    classDef bad fill:#a3202c,stroke:#6b111a,color:#fff
    class U,DP,J,K cit
    class GR dat
    class L,AT,ST,DI,AU off
    class WJ,AP ai
    class WO,FC,IL,IN fld
```

- **One case, many records.** Status, evidence, approvals and disputes all point to the same grievance.
- **Shared incidents keep separate references.** Ten people can report one leak, and each keeps their own case.
- **Location has its own table**, so exact coordinates can be protected separately.

[Migrations](STEELIX/01_Source_Code/Database/migrations/)

## Security and responsible AI

> [!IMPORTANT]
> AI cannot reject a grievance, decide liability or close a sensitive case. These limits are enforced in backend code, whatever a model suggests.


- **Access:** Supabase JWTs, server-side role and jurisdiction checks, and PostgreSQL row-level security
- **Privacy:** sensitive and identity-hidden cases are left out of map coordinates, and messages to citizens leave out worker names and phone numbers
- **Evidence:** private storage, file validation and signed links
- **Webhooks:** signature verification and replay protection
- **Retries:** idempotency keys stop a weak connection from creating duplicate cases
- **Audit:** consequential actions record the actor, action, time and policy reference
- **Tracing:** sensitive fields are redacted before traces leave the system

## Seven HackFusion extensions

| # | Extension | Where to look |
|:-:|:--|:--|
| 01 | Live policy and schema changes | [Versioned policy](STEELIX/01_Source_Code/Backend/app/features/versioned_policy/) |
| 02 | Adversarial input and prompt injection | [Guardrails](STEELIX/01_Source_Code/Backend/app/features/ai_case/guardrails.py) · [tests](STEELIX/01_Source_Code/Backend/tests/test_ai_b01_runtime.py) |
| 03 | Department dependencies and hand-off loops | [Task plans](STEELIX/01_Source_Code/Backend/app/features/v4_task_plan/) · [reassignment](STEELIX/01_Source_Code/Backend/app/features/reassignment/) |
| 04 | Field verification and anti-spoofing | [Evidence rubrics](STEELIX/01_Source_Code/Backend/app/features/v4_rubrics/) · [tests](STEELIX/01_Source_Code/Backend/tests/test_d2_day3_evidence_comparison_and_disputes.py) |
| 05 | Silent citizens and poor connectivity | [Offline drafts](STEELIX/01_Source_Code/Frontend/Web/src/features/offline-drafts/) · [consultation](STEELIX/01_Source_Code/Backend/app/features/v4_consultation/) |
| 06 | Recurring hotspots and root causes | [Incident grouping](STEELIX/01_Source_Code/Backend/app/features/v4_incidents/) · [recurrence](STEELIX/01_Source_Code/Backend/app/features/v4_recurrence/) |
| 07 | Reopening and missed deadlines | [Disputes](STEELIX/01_Source_Code/Backend/app/services/v4_dispute_reopen.py) · [escalation](STEELIX/01_Source_Code/Backend/app/features/operations_intelligence/escalation.py) |

The [test walkthrough](STEELIX/04_Test_Cases/Test_Cases.pdf) gives the inputs and expected results for each one.

## Technology

| Layer | Stack |
|:--|:--|
| **Web** | React 19, TypeScript 6, Vite 8, Tailwind CSS 4, Leaflet, Three.js, GSAP |
| **Mobile** | Tauri 2, Rust, React |
| **API** | Python 3.14, FastAPI, Pydantic 2, SQLAlchemy, psycopg 3 |
| **Agents** | LangGraph, Google Gen AI SDK, 768-dimension embeddings |
| **Data** | Supabase Auth and Storage, PostgreSQL, PostGIS, pgvector |
| **Automation** | PostgreSQL job queue, n8n, Gmail, Meta WhatsApp Cloud, Twilio, ElevenLabs |
| **Observability** | Langfuse, LangSmith, Arize |
| **Quality** | pytest, Ruff, Vitest, Playwright, axe-core, ESLint |

## Repository structure

```text
STEELIX/
├── 01_Source_Code/
│   ├── Backend/            FastAPI app, agents, worker and tests
│   │   └── app/
│   │       ├── api/v1/     Core HTTP routes
│   │       ├── features/   One folder per capability
│   │       ├── jobs/       Workflow worker
│   │       └── services/   Case, evidence and geospatial services
│   ├── Frontend/
│   │   ├── Web/            Citizen, officer and admin portals
│   │   └── Mobile/         Android citizen app
│   ├── Database/           SQL migrations and storage policies
│   └── Other_Files/        Dockerfile, contracts, data, n8n, voice, extension
├── 02_Documentation/       Overview PDF, architecture and README artwork
├── 03_Demo/Screenshots/    Product and map screenshots
├── 04_Test_Cases/          Test report, sample data and offline checks
├── 05_Presentation/        Project slides
├── 06_Setup_Instructions/  Installation and environment guides
└── run_project.py          Starts the API, worker and web app
```

## Run it locally

**You need** Python 3.14, Node.js 22.12+ or 24, pnpm 10.33 and a Supabase project with PostGIS and vector enabled.

**1. Clone and install**

```powershell
git clone https://github.com/Ombhurke/Hack_fusion_4.git
cd Hack_fusion_4/STEELIX
py -3.14 -m venv 01_Source_Code/Backend/.venv
01_Source_Code/Backend/.venv/Scripts/python.exe -m pip install -e 01_Source_Code/Backend
pnpm --dir 01_Source_Code/Frontend/Web install --frozen-lockfile
```

**2. Configure**

```powershell
Copy-Item 01_Source_Code/Other_Files/hackfusion-grievance-platform/.env.example .env
```

- Fill in the Supabase, database and LLM values in `STEELIX/.env`. The [environment guide](STEELIX/06_Setup_Instructions/Environment_Configuration.md) explains each one.
- Apply the SQL in [Database/migrations](STEELIX/01_Source_Code/Database/migrations/) once, in timestamp order. Skip the `proposals` folder.
- The [installation guide](STEELIX/06_Setup_Instructions/Installation_Guide.md) covers seed data and the first administrator.

**3. Start the API, worker and web app together**

```powershell
python run_project.py
```

The web app opens on http://127.0.0.1:5173 and the API on http://127.0.0.1:8000. Press Ctrl+C to stop everything.

<details>
<summary><b>Start each process by hand</b></summary>
<br>

Put the server values in `01_Source_Code/Other_Files/hackfusion-grievance-platform/.env` and the three `VITE_` values in `01_Source_Code/Frontend/.env`. Open three terminals in `01_Source_Code`.

```powershell
# Terminal 1: API
cd Backend
$env:PYTHONPATH = "../Other_Files/hackfusion-grievance-platform"
.venv/Scripts/python.exe -m uvicorn app.main:app --port 8000
```

```powershell
# Terminal 2: workflow worker
cd Backend
$env:PYTHONPATH = "../Other_Files/hackfusion-grievance-platform"
.venv/Scripts/python.exe -m app.jobs.workflow_worker
```

```powershell
# Terminal 3: web app
pnpm --dir Frontend/Web dev
```

</details>

| Page | Path |
|:--|:--|
| Report a problem | `/portal/report` |
| Officer queue | `/officer/grievances` |
| Operations Center and maps | `/officer/agentic` |
| Administration | `/admin` |

**No accounts or keys?** Run the nine offline policy checks in [Testing](#testing).

## Deployment

```mermaid
%%{init: {'theme':'base','themeVariables':{'primaryColor':'#e4f0fb','primaryBorderColor':'#1d5b79','primaryTextColor':'#0d2233','lineColor':'#4d86a3','secondaryColor':'#dff3ef','tertiaryColor':'#f0f8ff','clusterBkg':'#f0f8ff','clusterBorder':'#a9cbe0','titleColor':'#0d2233','edgeLabelBackground':'#ffffff','fontFamily':'Inter, Segoe UI, sans-serif','actorBkg':'#1d5b79','actorTextColor':'#ffffff','actorBorder':'#0d2233','actorLineColor':'#7fa9c0','signalColor':'#4d86a3','signalTextColor':'#4d86a3','labelBoxBkgColor':'#e4f0fb','labelTextColor':'#0d2233','sequenceNumberColor':'#ffffff','loopTextColor':'#4d86a3','noteBkgColor':'#fff3dc','noteTextColor':'#0d2233'}}}%%
flowchart LR
    R["GitHub<br/>master"] --> V["Vercel<br/>static web app"]
    R --> N["Render<br/>Docker API"]
    U["Browser"] --> V
    U -->|"/api/v1"| N
    U -->|sign in| Q["Supabase"]
    N --> Q
    H["Worker process<br/>runs separately"] --> Q
    classDef cit fill:#1d5b79,stroke:#0d2233,color:#fff
    classDef ai fill:#0b7a6f,stroke:#06463f,color:#fff
    classDef off fill:#a85a08,stroke:#6b3904,color:#fff
    classDef fld fill:#7a3fa0,stroke:#4d2468,color:#fff
    classDef dat fill:#0d2233,stroke:#4d86a3,color:#fff
    classDef bad fill:#a3202c,stroke:#6b111a,color:#fff
    class R,U cit
    class V,N ai
    class Q dat
    class H off
```

| Setting | Frontend, Vercel | Backend, Render |
|:--|:--|:--|
| **Root** | `STEELIX/01_Source_Code/Frontend/Web` | `STEELIX/01_Source_Code` |
| **Build** | `pnpm build`, output `dist` | [Dockerfile](STEELIX/01_Source_Code/Other_Files/hackfusion-grievance-platform/Dockerfile) |
| **Config** | [vercel.json](STEELIX/01_Source_Code/Frontend/Web/vercel.json) sends every route to the app | [render.yaml](render.yaml) |
| **Point it at the other side** | `VITE_API_BASE_URL=https://loksuno-api.onrender.com` | `CORS_ORIGINS=https://hack-fusion-4.vercel.app` |
| **Also required** | `VITE_SUPABASE_URL`, `VITE_SUPABASE_PUBLISHABLE_KEY` | `DATABASE_URL`, `SUPABASE_*`, `PUBLIC_APP_BASE_URL`, `PUBLIC_API_BASE_URL`, `LLM_*` |

- **The Render blueprint starts the API only.** Queued agent jobs need the workflow worker running as its own process against the same database.
- `VITE_` values are built into the public bundle. Never put a secret in one.

## Testing

Run these from `STEELIX/01_Source_Code`.

```powershell
# Nine offline policy checks. No account or key needed.
Backend/.venv/Scripts/python.exe ../04_Test_Cases/check_examples.py .

# Web types and hotspot scoring
pnpm --dir Frontend/Web typecheck
pnpm --dir Frontend/Web exec vitest run talukaHotspot

# Backend: task plans, guardrails, copilot and operations
cd Backend
$env:PYTHONPATH = "../Other_Files/hackfusion-grievance-platform"
.venv/Scripts/python.exe -m pytest -q tests/v4/A06 tests/test_ai_b01_runtime.py tests/test_ai_b06_copilot.py tests/test_operations_intelligence.py
```

Some other backend tests expect the original folder names. Rebuild that layout with [assemble.py](STEELIX/06_Setup_Instructions/assemble.py) before running the full suite.

Results recorded in the [validation notes](STEELIX/04_Test_Cases/Validation.md):

| Suite | Result |
|:--|:--|
| Policy, guardrails, evidence and disputes | 52 passed, 4 failed |
| Operations, prediction, feedback and incidents | 84 passed |
| Portals, contractor replies, voice and outreach | 93 passed |
| Web: offline, escalation, feedback and replay | 17 passed, 1 failed |

The validation notes explain each failure. The four backend failures also occur on the earlier baseline.

## Known limits

- The free Render plan sleeps, so the first request is slow.
- The public transparency summary is disabled until its anonymisation provider is set up.
- 3D pins mark confirmed places. Trees, vehicles and building colours are illustrative.
- Taluka boundaries come from OpenStreetMap and are not an official government source.
- Email, WhatsApp and voice need your own provider accounts and approved test recipients.

## Documents

[Project overview](STEELIX/02_Documentation/Project_Overview.pdf) · [Evaluation guide](STEELIX/02_Documentation/README.md) · [Architecture diagram](STEELIX/02_Documentation/Architecture_Diagram.png) · [Test cases](STEELIX/04_Test_Cases/Test_Cases.pdf) · [Presentation](STEELIX/05_Presentation/Project_Presentation.pptx) · [All screenshots](STEELIX/03_Demo/Screenshots/) · [HackFusion brief](STEELIX/01_Source_Code/Other_Files/hackfusion-grievance-platform/hackfusion%204%20PS%20.pdf)

## Credits

- README artwork is composed from real LokSuno screens and maps
- Map data © [OpenStreetMap contributors](https://www.openstreetmap.org/copyright), ODbL 1.0, and Overture Maps
- 3D city base created with [Mini Skyline](https://miniskyline.com). Full notices: [Hazur Sahib](STEELIX/01_Source_Code/Frontend/Web/public/city/hazur-CREDITS.txt), [SGGS](STEELIX/01_Source_Code/Frontend/Web/public/city/sggs-CREDITS.txt), [Nanded](STEELIX/01_Source_Code/Frontend/Web/public/city/nanded-CREDITS.txt)
- Satellite tiles © Esri, Maxar, Earthstar Geographics

<div align="center">

**Built by Team STEELIX for HackFusion 4.0** · [Contributors](https://github.com/Ombhurke/Hack_fusion_4/graphs/contributors)

[Open LokSuno](https://hack-fusion-4.vercel.app/)

</div>
