# HackFusion Grievance Redressal Platform

An agentic, multilingual grievance-redressal platform designed for the current HackFusion grievance problem statement. The system is intended to support citizen intake, evidence-backed case processing, policy-controlled actions, incident grouping, proactive SLA monitoring and human oversight.

> **Project status: Planning complete — Stages 0–6 approved on 25 November 2026 (DEC-033); implementation authorised from M0.** The department-specific working-day SLA, LangGraph-first orchestration, Supabase Auth provider, private photo/PDF evidence storage and deterministic non-sensitive auto-resolution rules are approved. The user-facing sign-in method remains intentionally undecided. Implementation must follow the approved M0–M8 roadmap and begin with architecture POCs; production deployment is not authorised.

## Project principles

The platform must preserve an individual grievance reference and audit history for every citizen report. Similar complaints may be linked to a root incident, but must never be silently discarded or merged in a way that removes individual tracking. The supplied category master is the policy source of truth. Sensitive grievances require human review and must never be automatically resolved or closed. Eligible non-sensitive cases may reach `RESOLVED` only after deterministic policy and completion checks; `CLOSED` remains a separate explicit confirmation/authorised approval step. The system must not automatically reject grievances or determine legal liability. Retrieved historical cases and model-generated summaries or risk scores are supporting information, not verified facts.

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
5. All planning stages (0–6) are approved. Begin implementation at M0 in the Stage 6 roadmap. Complete or explicitly disposition the Stage 4 proof-of-concept gates as the first implementation spikes before depending on the corresponding integrations.

## Source data

The supplied category master, grievance history and department directory are synthetic data for local development and prototyping. They are not official government records. The placeholder contact details and webhook identifiers are non-operational and must never be contacted. See `data/source/README.md` and `data/manifests/source-data-manifest.json`.

## Development status

The project has an approved Stage 4 architecture, Stage 5 security/testing/evaluation baseline and Stage 6 implementation roadmap. LangGraph is the sole orchestration runtime; LangChain core/integrations may be used selectively without a second agent loop. The Stage 4 POCs, exact dependency/model versions and measured performance baselines are first implementation tasks under M0. The sign-in method is not selected. Do not assume that a directory's existence means its implementation has been approved.
