# HackFusion Grievance Redressal Platform

An agentic, multilingual grievance-redressal platform designed for the current HackFusion grievance problem statement. The system is intended to support citizen intake, evidence-backed case processing, policy-controlled actions, incident grouping, proactive SLA monitoring and human oversight.

> **Project status: Core Citizen, Officer, Supervisor, and Admin platform implemented across Phases A–G.** See [`docs/README.md`](docs/README.md) and [`docs/architecture/route-command-effect-recovery-map.md`](docs/architecture/route-command-effect-recovery-map.md) for active portals, FastAPI endpoints, LangGraph runtimes, migrations, and verification boundaries.

## Project principles

The platform must preserve an individual grievance reference and audit history for every citizen report. Similar complaints may be linked to a root incident, but must never be silently discarded or merged in a way that removes individual tracking. The supplied category master is the policy source of truth. Sensitive grievances must never be automatically closed, and the system must not automatically reject grievances or determine legal liability. Retrieved historical cases and model-generated summaries or risk scores are supporting information, not verified facts.

The backend is responsible for enforcing permissions, business rules and state transitions. AI agents may interpret, retrieve, recommend and coordinate permitted operations, but they cannot override deterministic policy constraints. Every consequential agent action must be traceable to an execution event and an audit record.

## Repository layout

- `docs/` contains planning, architecture, research, API, security, testing and operational documentation.
- `data/source/` holds unchanged source datasets and the official usage guide. These are synthetic demonstration assets only.
- `data/processed/` and `data/generated/` hold reproducible derivatives and generated evaluation data; never edit source files in place.
- `contracts/` contains versioned API, event and schema contracts shared across components.
- `backend/` contains the FastAPI application, domain logic, agents, workflows, integrations and backend tests.
- `frontend/` contains the React application, citizen and officer experiences, and agent-operations visualisations.
- `evaluation/` contains public evaluation tooling. Hidden acceptance scenarios and their expected results belong in a separate private repository.
- `infrastructure/` and `scripts/` contain deployment configuration and repeatable developer utilities.

## Initial setup

1. Create a private GitHub repository named `hackfusion-grievance-platform` with `main` as its default branch.
2. Clone it locally and copy this scaffold into the clone, or initialise Git in this directory and add the remote repository.
3. Download the official files using `python scripts/setup/download_source_data.py` after reviewing the source-data notice.
4. Review `AGENTS.md` before using an AI coding agent.
5. Review [`docs/README.md`](docs/README.md) and [`docs/architecture/route-command-effect-recovery-map.md`](docs/architecture/route-command-effect-recovery-map.md) for local backend/frontend startup and verification instructions.

## Source data

The supplied category master, grievance history and department directory are synthetic data for local development and prototyping. They are not official government records. The placeholder contact details and webhook identifiers are non-operational and must never be contacted. See `data/source/README.md` and `data/manifests/source-data-manifest.json`.

## Development status

All core citizen, officer, supervisor, and platform-admin portals are implemented across Phases A–G (`backend/app` FastAPI + LangGraph + PostgreSQL RLS + `frontend/src` React + Vite) alongside [`docs/architecture/route-command-effect-recovery-map.md`](docs/architecture/route-command-effect-recovery-map.md). Keep `AGENTS.md` and `docs/AGENTS.md` contracts intact when modifying services, RLS transactions, or AI guardrails.

## LokSuno v4.1 Integrated Architecture (`A01–A11` + `B01–B11`)

- **Shared Contracts (`contracts/v4/`):** Versioned `C1–C7` Pydantic DTOs (`1.0.0`), `VirtualClock` (`Asia/Kolkata` `2026-12-25` test freeze), and contractor synthetic workbooks (`LokSuno_Contractors_Template.xlsx`, `LokSuno_Contractors_Synthetic.xlsx`).
- **Developer A Modules (`A01–A10`):** Durable workflow runtime (`v4_runtime`), investigation & ownership (`v4_investigation`), shared incident coordination (`v4_incidents`), 22-column contractor eligibility (`v4_eligibility`), DAG work-order plans (`v4_task_plan`), outbound fieldwork dispatch & reply classifier (`v4_dispatch`), canonical `R00–R10` / `R99` decision engine (`v4_decisions` + `status_transitions/v4_decision_adapter.py`), explicit contest vs. municipality dispute/reassignment policy (`v4_dispute_reopen.py` + `reassignment/v4_policy.py`), and unified trace export & measured telemetry (`v4_telemetry` + `execution_explorer.py`).
- **Developer B Modules (`B01–B10`):** Private proof intake & derivatives (`v4_proof`), 4-department evidence rubrics (`v4_rubrics`), milestone notices (`v4_notices`), 7-day citizen consultation rounds (`v4_consultation`), frozen response coverage snapshots (`v4_coverage`), independent review desk (`v4_review`), read-only recurrence watch (`v4_recurrence`), Employee Policy Studio (`v4_studio`), and four-role v4 workspace (`v4_workspace` + `frontend/src/features/v4-*`).
- **Steward Wiring & Migrations (`A11 + B11`):**
  - All 8 scoped `/api/v1/v4/*` routers are registered in [`backend/app/main.py`](backend/app/main.py) via [`backend/app/features/v4_workspace/live_integration.py`](backend/app/features/v4_workspace/live_integration.py) with PostgreSQL RLS + Storage dependencies (failing closed with `401` unauthenticated / `503` when DB/storage is unconfigured).
  - Numbered SQL migrations `20261226000100`–`20261226001500` are catalogued in [`docs/v4/migration_manifest.json`](docs/v4/migration_manifest.json) with `FORCE ROW LEVEL SECURITY` and rollback instructions.
- **Explicit Pilot & Staging Boundaries:** Live Supabase migration push, live SMTP/Gmail dispatch credentials, live multimodal vision backend (`UnavailableVisionProvider` explicit fallback), and remote logged-out LangSmith trace URLs (`G18`) remain disabled/unverified until staging credentials and remote DB access are authorized.
