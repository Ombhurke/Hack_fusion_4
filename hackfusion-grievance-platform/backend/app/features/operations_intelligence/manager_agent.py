"""Bounded Manager Agent orchestration entry point (3 specialized capabilities only).

Capabilities:
1. `employee_configuration`: DB-backed V4 onboarding proposals via `employee_onboarding.py`.
2. `policy_research`: DB-first comparison + guarded Olostep official-domain search (never
   blindly activates or alters HackFusion lab policy).
3. `operations_diagnosis`: consumes existing `operations_intelligence` detections and ledger,
   deduplicates by `(incident_id, fingerprint)`, validates structured LLM output strictly,
   fails closed to deterministic rule-based diagnosis on provider/schema error, and NEVER
   auto-retries uncertain external actions.

Uses existing `HttpxDepartmentModelTransport` / `resolve_runtime_provider_and_model` and
persists safe redacted task history into `app.execution_events` (`manager.task.*`).
No freeform SQL, no shell, no secret access, no arbitrary tools, no separate runtime/truth.
"""

from __future__ import annotations

import asyncio
import json
import logging
import uuid
from datetime import UTC, datetime
from typing import Any, Literal

from fastapi import HTTPException
from pydantic import BaseModel, ConfigDict, Field, ValidationError

from app.core.auth import AuthenticatedCitizen
from app.core.config import Settings
from app.core.database import open_backend_service_transaction
from app.core.langfuse_tracing import redact_text
from app.features.department_ai.model_client import (
    DepartmentModelTransport,
    HttpxDepartmentModelTransport,
    ModelRuntimeError,
    ModelTurnMessage,
    _resolve_provider_api_key,
    resolve_runtime_provider_and_model,
)
from app.features.operations_intelligence import employee_onboarding as onboarding
from app.features.operations_intelligence import ledger as lg
from app.features.operations_intelligence import repository as repo
from app.features.operations_intelligence.detection import Finding, detect

logger = logging.getLogger("loksuno.operations_intelligence.manager_agent")

ManagerTaskType = Literal[
    "employee_configuration",
    "policy_research",
    "operations_diagnosis",
]

TASK_RECORDED = "manager.task.recorded"
DIAGNOSIS_RECORDED = "manager.diagnosis.recorded"

_SAFE_ACTIONS = Literal[
    "MANUAL_REVIEW",
    "GENERATE_ONBOARDING_PROPOSALS",
    "REVIEW_CHANNEL_CREDENTIALS",
    "PAUSE_CHANNEL_PROPOSAL",
    "LOWER_CONCURRENCY_PROPOSAL",
    "ESCALATE_TO_ADMIN",
    "CHECK_WORKER_HEALTH",
    "RECOVER_AFTER_EMPLOYEE_PUBLISH",
]


class DiagnosisOutput(BaseModel):
    """Strict structured output validated before any diagnosis is persisted or shown."""

    model_config = ConfigDict(extra="forbid")

    summary: str = Field(min_length=10, max_length=600)
    likely_root_cause: str = Field(min_length=5, max_length=300)
    recommended_action: _SAFE_ACTIONS
    evidence_citations: list[str] = Field(default_factory=list, max_length=12)
    requires_human_approval: bool = True
    uncertainty_note: str = Field(default="", max_length=300)


class ManagerTaskRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")

    task_type: ManagerTaskType
    reason: str = Field(default="Admin-initiated Manager Agent task", min_length=3, max_length=300)
    use_model: bool = False
    policy_source_id: str | None = Field(default=None, max_length=120)
    search_limit: int = Field(default=3, ge=1, le=5)
    department_ids: list[str] | None = None


def compare_notice_against_active_policy(
    *,
    notice_title: str,
    notice_text: str,
    effective_date: str | None,
    source_url: str,
    active_policy_version: str,
    active_category_ids: list[str],
    active_taluka_names: list[str],
    lab_dataset_authoritative: bool,
) -> dict[str, Any]:
    """Compare an external official notice against the active DB policy snapshot (read-only)."""
    lowered = f"{notice_title}\n{notice_text}".lower()
    matched_categories = sorted(
        cid for cid in active_category_ids if cid.lower() in lowered
    )
    matched_talukas = sorted(
        t for t in active_taluka_names if len(t) >= 4 and t.lower() in lowered
    )
    sentences = [
        s.strip()
        for s in notice_text.replace("\n", " ").split(".")
        if len(s.strip()) >= 20
    ]
    cited_passages = [redact_text(s, max_len=240) for s in sentences[:3]]
    uncertainty: list[str] = []
    if not effective_date:
        uncertainty.append("Effective date was not clearly stated in the notice text.")
    if not matched_categories:
        uncertainty.append("No active category ID was explicitly matched; manual mapping required.")
    if not matched_talukas:
        uncertainty.append(
            "No specific taluka override matched; jurisdiction scope needs human review."
        )
    if lab_dataset_authoritative:
        uncertainty.append(
            "HackFusion lab policy is authoritative; this notice is advisory only "
            "and cannot activate."
        )
    return {
        "source_url": source_url,
        "active_policy_version": active_policy_version,
        "effective_date_status": effective_date or "missing_or_unspecified",
        "matched_categories": matched_categories,
        "matched_talukas": matched_talukas,
        "cited_passages": cited_passages,
        "uncertainty_notes": uncertainty,
        "lab_policy_protected": lab_dataset_authoritative,
        "auto_activated": False,
        "requires_human_review": True,
    }


def _deterministic_diagnosis(finding: Finding) -> DiagnosisOutput:
    action: str = "MANUAL_REVIEW"
    if finding.category == "EMPLOYEE_UNAVAILABLE":
        action = "GENERATE_ONBOARDING_PROPOSALS"
    elif finding.category == "CHANNEL_CREDENTIAL_FAILURE":
        action = "REVIEW_CHANNEL_CREDENTIALS"
    elif finding.category in {"PROVIDER_UNAVAILABLE", "MESSAGE_NOT_DELIVERED"}:
        action = "PAUSE_CHANNEL_PROPOSAL"
    elif finding.category == "STALLED_WORKFLOW":
        action = "CHECK_WORKER_HEALTH"
    elif finding.category in {"CALL_OUTCOME_UNCERTAIN", "REPEATED_EXECUTION_FAILURE"}:
        action = "ESCALATE_TO_ADMIN"
    citations = [
        f"{finding.source_table}:{finding.source_record_id}",
        *(f"{k}={v}" for k, v in finding.evidence[:5]),
    ]
    return DiagnosisOutput(
        summary=redact_text(
            f"{finding.title}. Recommended: {finding.recommended_action}",
            max_len=600,
        ),
        likely_root_cause=redact_text(
            f"Detected by rule '{finding.category}' from event '{finding.source_event}'.",
            max_len=300,
        ),
        recommended_action=action,  # type: ignore[arg-type]
        evidence_citations=citations[:12],
        requires_human_approval=True,
        uncertainty_note=(
            "Deterministic rule-based diagnosis (no LLM call made; uncertain external actions "
            "are never auto-retried)."
        ),
    )


def _validate_diagnosis_citations(finding: Finding, citations: list[str]) -> list[str]:
    """Keep only citations grounded in the real source record and evidence facts."""
    allowed = {
        f"{finding.source_table}:{finding.source_record_id}",
        finding.source_record_id,
        *(f"{k}={v}" for k, v in finding.evidence),
        *(f"{k}: {v}" for k, v in finding.evidence),
    }
    grounded = [c.strip() for c in citations if c.strip() in allowed]
    if not grounded:
        raise ValueError("Model diagnosis cited no verifiable source record or evidence fact.")
    return grounded[:12]


def _model_diagnosis(
    finding: Finding,
    settings: Settings,
    *,
    transport: DepartmentModelTransport | None = None,
) -> tuple[DiagnosisOutput, str, str | None, bool]:
    """Request bounded structured diagnosis from configured provider; fail closed on any error.

    Returns `(diagnosis, method, error_code, model_succeeded)`.
    """
    provider, model_name = resolve_runtime_provider_and_model(settings)
    system_prompt = (
        "You are LokSuno's Operations Diagnosis assistant. Respond ONLY with a single JSON object "
        "matching keys: summary, likely_root_cause, recommended_action "
        "(one of MANUAL_REVIEW, GENERATE_ONBOARDING_PROPOSALS, REVIEW_CHANNEL_CREDENTIALS, "
        "PAUSE_CHANNEL_PROPOSAL, LOWER_CONCURRENCY_PROPOSAL, ESCALATE_TO_ADMIN, "
        "CHECK_WORKER_HEALTH, RECOVER_AFTER_EMPLOYEE_PUBLISH), "
        "evidence_citations (list containing ONLY exact source_table:source_record_id or "
        "label=value strings from input), requires_human_approval (boolean, true), "
        "uncertainty_note (string). "
        "Do NOT suggest auto-retrying uncertain external actions, fabricating facts, or SQL/shell."
    )
    user_payload = {
        "category": finding.category,
        "severity": finding.severity,
        "title": finding.title,
        "source_table": finding.source_table,
        "source_record_id": finding.source_record_id,
        "source_event": finding.source_event,
        "evidence": [{"label": k, "value": v} for k, v in finding.evidence],
        "recommended_rule_action": finding.recommended_action,
    }
    try:
        if transport is None:
            if provider != "local_vllm" and not _resolve_provider_api_key(settings, provider):
                return (
                    _deterministic_diagnosis(finding),
                    "deterministic_no_credentials",
                    "PROVIDER_NOT_CONFIGURED",
                    False,
                )
            tx: DepartmentModelTransport = HttpxDepartmentModelTransport(settings)
        else:
            tx = transport

        response = tx.complete_turn(
            provider=provider,
            model=model_name,
            temperature=0.0,
            timeout_seconds=min(float(settings.llm_timeout_seconds or 15.0), 15.0),
            max_tokens=512,
            messages=[
                ModelTurnMessage(role="system", content=system_prompt),
                ModelTurnMessage(role="user", content=json.dumps(user_payload)),
            ],
            tools=[],
        )
        raw_text = (response.text or "").strip()
        if not raw_text:
            raise ValueError("Empty model response text.")
        if raw_text.startswith("```"):
            raw_text = raw_text.strip("`").removeprefix("json").strip()
        parsed = json.loads(raw_text)
        validated = DiagnosisOutput.model_validate(parsed)
        validated.evidence_citations = _validate_diagnosis_citations(
            finding, validated.evidence_citations
        )
        validated.requires_human_approval = True
        return validated, f"model:{provider}/{model_name}", None, True
    except (ModelRuntimeError, ValidationError, ValueError, TypeError, Exception) as exc:
        logger.warning("Manager model diagnosis failed closed: %s", type(exc).__name__)
        return (
            _deterministic_diagnosis(finding),
            "deterministic_fallback",
            type(exc).__name__,
            False,
        )


def diagnose_findings(
    *,
    findings: list[Finding],
    settings: Settings,
    actor_kind: str,
    actor_id: str,
    use_model: bool = False,
    force_model_on_existing: bool = False,
    transport: DepartmentModelTransport | None = None,
    max_model_calls: int = 3,
    conn: Any | None = None,
) -> dict[str, Any]:
    """Deduplicate by `(incident_id, fingerprint)` and persist actionable diagnosis reports.

    When `use_model=True` and `force_model_on_existing=True`, an incident that only has a
    deterministic diagnosis may receive ONE bounded model diagnosis; repeated model calls for
    the same `(incident_id, fingerprint)` are always deduplicated to prevent repeated spend.
    """

    def _run_in_conn(active_conn: Any) -> dict[str, Any]:
        prior_rows = repo.load_manager_events(active_conn, "diagnosis")
        seen_any: set[tuple[str, str]] = set()
        seen_model: set[tuple[str, str]] = set()
        for r in prior_rows:
            pl = r["safe_payload"] or {}
            key = (str(r["correlation_id"]), str(pl.get("fingerprint") or ""))
            seen_any.add(key)
            if pl.get("model_succeeded") is True or str(pl.get("method") or "").startswith(
                "model:"
            ):
                seen_model.add(key)

        created: list[dict[str, Any]] = []
        skipped_dedup = 0
        model_calls = 0

        for f in findings:
            inc_id = str(f.incident_id)
            fp = lg.fingerprint(f)
            dedup_pair = (inc_id, fp)
            already_any = dedup_pair in seen_any
            already_model = dedup_pair in seen_model
            if already_model:
                skipped_dedup += 1
                continue
            if already_any and not (use_model and force_model_on_existing):
                skipped_dedup += 1
                continue
            error_code: str | None = None
            model_succeeded = False
            if use_model and model_calls < max_model_calls:
                model_calls += 1
                diagnosis, method, error_code, model_succeeded = _model_diagnosis(
                    f, settings, transport=transport
                )
            else:
                diagnosis, method = _deterministic_diagnosis(f), "deterministic_rules"
            payload = {
                "incident_id": inc_id,
                "dedup_key": f.dedup_key,
                "fingerprint": fp,
                "category": f.category,
                "severity": f.severity,
                "department_id": f.department_id,
                "grievance_id": f.grievance_id,
                "method": method,
                "model_succeeded": model_succeeded,
                "model_error_code": error_code,
                "auto_retry_external_action": False,
                "diagnosis": diagnosis.model_dump(mode="json"),
                "outcome": "DIAGNOSED",
                "note": diagnosis.summary[:240],
            }
            repo.append_manager_event(
                active_conn,
                DIAGNOSIS_RECORDED,
                f.incident_id,
                payload,
                actor_kind=actor_kind,
                actor_id=actor_id,
            )
            seen_any.add(dedup_pair)
            if model_succeeded:
                seen_model.add(dedup_pair)
            created.append(payload)

        return {
            "total_findings": len(findings),
            "diagnosed_new": len(created),
            "skipped_dedup": skipped_dedup,
            "model_calls_made": model_calls,
            "items": created,
        }

    if conn is not None:
        return _run_in_conn(conn)
    with open_backend_service_transaction(settings) as active_conn:
        repo.lock_ledger(active_conn)
        return _run_in_conn(active_conn)


def _record_task_event(
    settings: Settings,
    *,
    task_id: uuid.UUID,
    task_type: ManagerTaskType,
    actor_kind: str,
    actor_id: str,
    outcome: str,
    summary: str,
    details: dict[str, Any],
) -> None:
    try:
        with open_backend_service_transaction(settings) as conn:
            repo.append_manager_event(
                conn,
                TASK_RECORDED,
                task_id,
                {
                    "task_id": str(task_id),
                    "task_type": task_type,
                    "outcome": outcome,
                    "note": redact_text(summary, max_len=240),
                    "details": details,
                },
                actor_kind=actor_kind,
                actor_id=actor_id,
            )
    except Exception as exc:
        logger.warning("Could not persist manager task history: %s", type(exc).__name__)


def run_manager_task(
    actor: AuthenticatedCitizen,
    settings: Settings,
    request: ManagerTaskRequest,
    *,
    transport: DepartmentModelTransport | None = None,
) -> dict[str, Any]:
    """Single bounded Manager entry point covering the 3 authorized capabilities."""
    scope = repo.resolve_scope(actor, settings)
    if not scope.is_platform_admin:
        raise HTTPException(
            403, "Only a platform administrator can invoke Manager Agent tasks."
        )
    task_id = uuid.uuid4()
    started_at = datetime.now(UTC).isoformat()

    if request.task_type == "employee_configuration":
        result = onboarding.propose_onboarding(
            actor,
            settings,
            reason=request.reason,
            department_ids=request.department_ids,
        )
        summary = (
            f"Generated {result['created_count']} onboarding proposal(s), "
            f"{result['deduped_existing_pending']} deduplicated, "
            f"{result['skipped_noop']} noop ({result['policy_version']})."
        )
        _record_task_event(
            settings,
            task_id=task_id,
            task_type=request.task_type,
            actor_kind="admin",
            actor_id=str(actor.user_id),
            outcome="SUCCEEDED",
            summary=summary,
            details={
                "policy_version": result["policy_version"],
                "created_count": result["created_count"],
                "deduped": result["deduped_existing_pending"],
                "skipped_noop": result["skipped_noop"],
            },
        )
        return {
            "task_id": str(task_id),
            "task_type": request.task_type,
            "started_at": started_at,
            "outcome": "SUCCEEDED",
            "summary": summary,
            "result": result,
        }

    if request.task_type == "operations_diagnosis":
        now = datetime.now(UTC)
        with open_backend_service_transaction(settings) as conn:
            repo.lock_ledger(conn)
            snapshot, _loaded = repo.load_snapshot(conn, scope)
            findings = detect(snapshot, now)
            diag = diagnose_findings(
                findings=findings,
                settings=settings,
                actor_kind="admin",
                actor_id=str(actor.user_id),
                use_model=request.use_model,
                force_model_on_existing=request.use_model,
                transport=transport,
                conn=conn,
            )
        summary = (
            f"Diagnosed {diag['diagnosed_new']} new/changed finding(s), "
            f"{diag['skipped_dedup']} skipped by dedup, "
            f"{diag['model_calls_made']} model call(s)."
        )
        _record_task_event(
            settings,
            task_id=task_id,
            task_type=request.task_type,
            actor_kind="admin",
            actor_id=str(actor.user_id),
            outcome="SUCCEEDED",
            summary=summary,
            details={
                "total_findings": diag["total_findings"],
                "diagnosed_new": diag["diagnosed_new"],
                "skipped_dedup": diag["skipped_dedup"],
                "model_calls_made": diag["model_calls_made"],
            },
        )
        return {
            "task_id": str(task_id),
            "task_type": request.task_type,
            "started_at": started_at,
            "outcome": "SUCCEEDED",
            "summary": summary,
            "result": diag,
        }

    # Capability 3: Policy Research (DB-first, Olostep only when configured & within budget)
    from app.features.ai_support.config import get_ai_support_settings
    from app.features.public_info.dependencies import (
        get_olostep_client,
        get_policy_monitor_repository,
        get_policy_monitor_service,
    )
    from app.features.public_info.olostep_source import OlostepError, discover_notices

    ai_cfg = get_ai_support_settings()
    with open_backend_service_transaction(settings) as conn:
        bundle = onboarding.load_db_onboarding_bundle(conn, settings)

    db_summary = {
        "policy_version": bundle.policy_version,
        "policy_snapshot_id": bundle.policy_snapshot_id,
        "department_count": len(bundle.departments),
        "category_count": len(bundle.categories),
        "local_rule_count": len(bundle.local_rules),
        "lab_dataset_authoritative": ai_cfg.policy_lab_dataset_authoritative,
    }

    olostep = get_olostep_client(ai_cfg)
    if olostep is None or not request.policy_source_id:
        reason_note = (
            "Olostep is disabled or unconfigured; DB-first policy snapshot returned."
            if olostep is None
            else "No policy_source_id supplied; DB-first policy snapshot returned."
        )
        result = {
            "mode": "db_first_only",
            "olostep_invoked": False,
            "auto_activated": False,
            "db_policy": db_summary,
            "note": reason_note,
        }
        _record_task_event(
            settings,
            task_id=task_id,
            task_type=request.task_type,
            actor_kind="admin",
            actor_id=str(actor.user_id),
            outcome="DB_FIRST_ONLY",
            summary=reason_note,
            details={"policy_version": bundle.policy_version, "olostep_invoked": False},
        )
        return {
            "task_id": str(task_id),
            "task_type": request.task_type,
            "started_at": started_at,
            "outcome": "DB_FIRST_ONLY",
            "summary": reason_note,
            "result": result,
        }

    monitor_repo = get_policy_monitor_repository()
    monitor = get_policy_monitor_service(repo=monitor_repo, ai_settings=ai_cfg, olostep=olostep)
    try:
        discovered = asyncio.run(
            discover_notices(
                monitor,
                olostep,
                request.policy_source_id,
                limit=request.search_limit,
            )
        )
        comparisons = []
        cat_ids = [c.category_id for c in bundle.categories]
        taluka_names = sorted(
            {j.name for j in bundle.jurisdictions if j.jurisdiction_level == "TALUKA"}
        )
        for rev_id in discovered.created_review_ids:
            review = monitor_repo.get_review(rev_id)
            if review is None:
                continue
            extract_parts = [
                review.facts.extract if review.facts and review.facts.extract else "",
                review.diff_summary or "",
                " ".join(review.added_lines[:8]),
                review.proposed_knowledge_markdown[:1500]
                if review.proposed_knowledge_markdown
                else "",
            ]
            notice_text = "\n".join(p.strip() for p in extract_parts if p and p.strip())
            comp = compare_notice_against_active_policy(
                notice_title=review.title,
                notice_text=notice_text,
                effective_date=(
                    review.facts.effective_date.isoformat()
                    if review.facts and review.facts.effective_date
                    else (
                        review.effective_at.date().isoformat()
                        if review.effective_at
                        else None
                    )
                ),
                source_url=review.source_url,
                active_policy_version=bundle.policy_version,
                active_category_ids=cat_ids,
                active_taluka_names=taluka_names,
                lab_dataset_authoritative=ai_cfg.policy_lab_dataset_authoritative,
            )
            comp["review_id"] = review.review_id
            comp["content_hash"] = review.content_hash
            comp["diff_summary"] = review.diff_summary
            comparisons.append(comp)
        result = {
            "mode": "olostep_guarded_discovery",
            "olostep_invoked": True,
            "auto_activated": False,
            "db_policy": db_summary,
            "discovery": discovered.model_dump(mode="json"),
            "comparisons": comparisons,
        }
        outcome = "SUCCEEDED"
        summary = (
            f"Discovered {len(discovered.created_review_ids)} candidate notice(s) for review "
            f"(credits {discovered.credits_used_today}/{discovered.daily_credit_limit}); "
            "no policy was auto-activated."
        )
    except OlostepError as exc:
        result = {
            "mode": "olostep_blocked",
            "olostep_invoked": False,
            "auto_activated": False,
            "db_policy": db_summary,
            "error_code": exc.code,
            "note": str(exc),
        }
        outcome = "BLOCKED"
        summary = f"Olostep policy search blocked safely ({exc.code}); active policy unchanged."

    _record_task_event(
        settings,
        task_id=task_id,
        task_type=request.task_type,
        actor_kind="admin",
        actor_id=str(actor.user_id),
        outcome=outcome,
        summary=summary,
        details={"policy_version": bundle.policy_version, "outcome": outcome},
    )
    return {
        "task_id": str(task_id),
        "task_type": request.task_type,
        "started_at": started_at,
        "outcome": outcome,
        "summary": summary,
        "result": result,
    }


def list_manager_tasks_and_diagnoses(
    actor: AuthenticatedCitizen, settings: Settings, *, limit: int = 50
) -> dict[str, Any]:
    scope = repo.resolve_scope(actor, settings)
    if not scope.is_platform_admin:
        raise HTTPException(
            403, "Only a platform administrator can view Manager Agent task history."
        )
    with open_backend_service_transaction(settings) as conn:
        task_rows = repo.load_manager_events(conn, "task")
        diag_rows = repo.load_manager_events(conn, "diagnosis")
    tasks = [
        {
            "event_id": str(r["correlation_id"]),
            "occurred_at": r["occurred_at"].isoformat()
            if hasattr(r["occurred_at"], "isoformat")
            else str(r["occurred_at"]),
            "actor_kind": r["actor_kind"],
            **(r["safe_payload"] or {}),
        }
        for r in reversed(task_rows[-limit:])
    ]
    diagnoses = [
        {
            "event_id": str(r["correlation_id"]),
            "occurred_at": r["occurred_at"].isoformat()
            if hasattr(r["occurred_at"], "isoformat")
            else str(r["occurred_at"]),
            "actor_kind": r["actor_kind"],
            **(r["safe_payload"] or {}),
        }
        for r in reversed(diag_rows[-limit:])
    ]
    return {"tasks": tasks, "diagnoses": diagnoses}
