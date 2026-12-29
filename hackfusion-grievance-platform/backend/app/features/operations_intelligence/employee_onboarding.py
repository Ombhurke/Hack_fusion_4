"""Shared DB-backed V4 AI Employee onboarding, proposal, approval, and recovery service.

Reuses:
- Active published policy snapshot in PostgreSQL (`app.policy_snapshots`, `app.departments`,
  `app.category_master`, `app.jurisdictions`, `app.policy_local_rules`).
- Existing `DepartmentAiService` validation, draft upsert, and immutable revision publishing.
- Existing `app.execution_events` (`manager.config_proposal.*`, `manager.recovery.*`) ledger.
- Existing `DepartmentOperationsService.retry_job` for exactly-once recovery of cases blocked
  by `V4_EMPLOYEE_NOT_PUBLISHED`.

Safety invariants:
- Preview is strictly read-only and writes ZERO live configuration.
- Zero invented tools, templates, contacts, or models; every proposal is validated against
  `TOOL_CATALOG`, `CAPABILITY_CATALOG`, `PROVIDER_CATALOG`, and
  `validate_department_employee_draft(...)`.
- Never auto-publishes, never silently overwrites an existing employee revision, and rejects
  stale policy snapshots or stale draft versions.
"""

from __future__ import annotations

import hashlib
import json
import uuid
from dataclasses import dataclass, field
from typing import Any

from fastapi import HTTPException
from pydantic import ValidationError

from app.core.auth import AuthenticatedCitizen
from app.core.config import Settings
from app.core.database import open_backend_service_transaction
from app.core.langfuse_tracing import redact_text
from app.features.audit.schemas import AuditEventInput
from app.features.audit.service import record_audit_event
from app.features.department_ai.catalog import (
    CAPABILITY_CATALOG,
    TOOL_CATALOG,
)
from app.features.department_ai.model_client import resolve_runtime_provider_and_model
from app.features.department_ai.operations_schemas import RetryJobRequest
from app.features.department_ai.operations_service import DepartmentOperationsService
from app.features.department_ai.schemas import (
    CapabilityId,
    CategoryPolicySummary,
    DepartmentEmployeeDraftInput,
    DepartmentReferenceOption,
    EscalationPolicy,
    JurisdictionReferenceOption,
    OperationalLimits,
    PublishEmployeeRequest,
    ToolGrantInput,
)
from app.features.department_ai.service import DepartmentAiService
from app.features.department_ai.validators import (
    sanitize_single_line_name,
    validate_department_employee_draft,
)
from app.features.operations_intelligence import repository as repo

ONBOARDING_POLICY_VERSION = "manager-onboarding-v1"
PROPOSAL_CREATED = "manager.onboarding_proposal.created"
PROPOSAL_PUBLISHING = "manager.onboarding_proposal.publishing"
PROPOSAL_APPROVED = "manager.onboarding_proposal.approved"
PROPOSAL_REJECTED = "manager.onboarding_proposal.rejected"
PROPOSAL_FAILED = "manager.onboarding_proposal.failed"
ONBOARDING_EVENT_FAMILY = "onboarding_proposal"
RECOVERY_RESUMED = "manager.recovery.missing_employee_resumed"

DEFAULT_ONBOARDING_CAPABILITIES: tuple[CapabilityId, ...] = (
    "grievance_triage",
    "policy_lookup",
    "evidence_review",
    "communication_drafting",
    "sla_monitoring",
    "escalation_routing",
    "knowledge_retrieval",
)

# Strictly real registered keys from app.features.department_ai.catalog.TOOL_CATALOG.
DEFAULT_READ_ALLOW_TOOLS: tuple[str, ...] = (
    "case.get",
    "case.search",
    "copilot_retrieve_sop",
    "copilot_summarise_case",
    "analyse_evidence",
    "evaluate_sla_followup",
    "knowledge.retrieve",
    "history.search",
)
DEFAULT_PROPOSE_ALLOW_TOOLS: tuple[str, ...] = (
    "recommend_triage",
    "detect_related_incidents",
    "incident.propose_link",
)
DEFAULT_APPROVAL_REQUIRED_TOOLS: tuple[str, ...] = (
    "status.propose",
    "assignment.propose",
    "copilot_draft_reply",
    "verify_resolution",
)

DEFAULT_OPERATIONAL_LIMITS = OperationalLimits(
    max_steps_per_run=8,
    max_tool_calls_per_run=12,
    max_daily_runs=200,
    max_tokens_per_run=24576,
    timeout_seconds=90,
)


def default_tool_grants() -> list[ToolGrantInput]:
    """Return validated registered tool grants with strict approval gates on writes."""
    grants: list[ToolGrantInput] = []
    for name in (*DEFAULT_READ_ALLOW_TOOLS, *DEFAULT_PROPOSE_ALLOW_TOOLS):
        if name in TOOL_CATALOG:
            grants.append(ToolGrantInput(tool_name=name, permission_mode="allow"))
    for name in DEFAULT_APPROVAL_REQUIRED_TOOLS:
        if name in TOOL_CATALOG:
            grants.append(ToolGrantInput(tool_name=name, permission_mode="require_approval"))
    return grants


def default_escalation_policy() -> EscalationPolicy:
    return EscalationPolicy(
        approval_mode="strict_human_approval",
        require_human_approval_for=[
            name
            for name in (*DEFAULT_APPROVAL_REQUIRED_TOOLS, "incident.propose_link")
            if name in TOOL_CATALOG
        ],
        allow_auto_close_sensitive=False,
        allow_auto_reject=False,
        bypass_human_review_on_sensitive=False,
    )


@dataclass(frozen=True)
class ExistingEmployeeState:
    department_id: uuid.UUID
    agent_id: uuid.UUID | None
    employee_name: str
    status: str
    draft_version: int
    published_revision_id: uuid.UUID | None
    published_revision_number: int | None
    model_provider: str
    model_name: str
    instructions: str
    operational_limits: dict[str, Any]
    tool_names: tuple[str, ...]
    enabled_capabilities: tuple[str, ...]


@dataclass(frozen=True)
class LocalRuleRef:
    category_id: str
    taluka_name: str
    jurisdiction_id: uuid.UUID | None
    department_id: uuid.UUID
    source_department_id: str
    sla_days: int
    require_review: bool
    policy_version: str


@dataclass(frozen=True)
class OnboardingReferenceBundle:
    """Authoritative reference snapshot (loaded from DB in production or fixtures in tests)."""

    policy_snapshot_id: str
    policy_version: str
    departments: list[DepartmentReferenceOption]
    jurisdictions: list[JurisdictionReferenceOption]
    categories: list[CategoryPolicySummary]
    local_rules: list[LocalRuleRef]
    existing_employees: dict[uuid.UUID, ExistingEmployeeState] = field(default_factory=dict)
    default_template_id: uuid.UUID | None = None
    default_template_version_id: uuid.UUID | None = None
    default_provider: str = "google_gemini"
    default_model: str = "gemini-2.5-flash"
    sla_days_by_category: dict[str, int] = field(default_factory=dict)
    identity_hiding_category_ids: frozenset[str] = field(default_factory=frozenset)
    knowledge_sources_by_dept: dict[uuid.UUID, list[str]] = field(default_factory=dict)
    data_source: str = "database"


def load_db_onboarding_bundle(conn: Any, settings: Settings) -> OnboardingReferenceBundle:
    """Load the active published policy snapshot and reference tables strictly from PostgreSQL."""
    snap_row = conn.execute(
        """
        SELECT id::text, version_tag
        FROM app.policy_snapshots
        WHERE is_active = true
        ORDER BY activated_at DESC NULLS LAST, created_at DESC
        LIMIT 1;
        """
    ).fetchone()
    if snap_row is None:
        raise HTTPException(
            status_code=409,
            detail="No active published policy snapshot exists in app.policy_snapshots.",
        )
    snapshot_id, version_tag = str(snap_row[0]), str(snap_row[1])

    dept_rows = conn.execute(
        """
        SELECT id, source_department_id, department_name, service_scope,
               jurisdiction_type, is_exempt_24x7
        FROM app.departments
        WHERE is_active = true
        ORDER BY source_department_id;
        """
    ).fetchall()
    departments = [
        DepartmentReferenceOption(
            id=r[0],
            source_department_id=str(r[1]),
            department_name=str(r[2]),
            service_scope=str(r[3] or ""),
            jurisdiction_type=str(r[4] or ""),
            is_exempt_24x7=bool(r[5]),
        )
        for r in dept_rows
    ]

    jur_rows = conn.execute(
        """
        SELECT id, jurisdiction_code, name, jurisdiction_level
        FROM app.jurisdictions
        ORDER BY jurisdiction_level, name;
        """
    ).fetchall()
    jurisdictions = [
        JurisdictionReferenceOption(
            id=r[0],
            jurisdiction_code=str(r[1]),
            name=str(r[2]),
            jurisdiction_level=str(r[3]),
        )
        for r in jur_rows
    ]

    cat_rows = conn.execute(
        """
        SELECT category_id, category_name, responsible_department_id,
               sla_days, sensitive, identity_hiding, auto_resolution_allowed
        FROM app.category_master
        ORDER BY category_id;
        """
    ).fetchall()
    categories = [
        CategoryPolicySummary(
            category_id=str(r[0]),
            category_name=str(r[1]),
            responsible_department_id=r[2],
            sensitive=bool(r[4]),
            auto_resolution_allowed=bool(r[6]),
        )
        for r in cat_rows
    ]
    sla_days_by_category = {str(r[0]): int(r[3] or 7) for r in cat_rows}
    identity_hiding_category_ids = frozenset(str(r[0]) for r in cat_rows if bool(r[5]))

    lr_rows = conn.execute(
        """
        SELECT category_id, taluka_name, jurisdiction_id, department_id,
               source_department_id, sla_days, require_review, policy_version
        FROM app.policy_local_rules
        WHERE policy_version = %s
        ORDER BY category_id, taluka_name;
        """,
        (version_tag,),
    ).fetchall()
    local_rules = [
        LocalRuleRef(
            category_id=str(r[0]),
            taluka_name=str(r[1]),
            jurisdiction_id=r[2],
            department_id=r[3],
            source_department_id=str(r[4]),
            sla_days=int(r[5] or 7),
            require_review=bool(r[6]),
            policy_version=str(r[7]),
        )
        for r in lr_rows
    ]

    emp_rows = conn.execute(
        """
        SELECT a.department_id, a.id, a.employee_name, a.status, a.draft_version,
               a.active_published_revision_id, r.revision_number,
               a.model_provider, a.model_name, a.instructions,
               a.operational_limits, a.enabled_capabilities,
               ARRAY(
                   SELECT t.tool_name FROM app.agent_tool_grants t
                   WHERE t.department_agent_id = a.id
                   ORDER BY t.tool_name
               ) AS tools
        FROM app.department_agents a
        LEFT JOIN app.department_agent_revisions r ON r.id = a.active_published_revision_id;
        """
    ).fetchall()
    existing_employees: dict[uuid.UUID, ExistingEmployeeState] = {}
    for r in emp_rows:
        existing_employees[r[0]] = ExistingEmployeeState(
            department_id=r[0],
            agent_id=r[1],
            employee_name=str(r[2]),
            status=str(r[3]),
            draft_version=int(r[4]),
            published_revision_id=r[5],
            published_revision_number=int(r[6]) if r[6] is not None else None,
            model_provider=str(r[7]),
            model_name=str(r[8]),
            instructions=str(r[9] or ""),
            operational_limits=dict(r[10] or {}),
            enabled_capabilities=tuple(sorted(str(c) for c in (r[11] or []))),
            tool_names=tuple(sorted(str(t) for t in (r[12] or []))),
        )

    tmpl_row = conn.execute(
        """
        SELECT t.id, v.id
        FROM app.agent_templates t
        JOIN app.agent_template_versions v ON v.template_id = t.id
        WHERE t.is_active = true
        ORDER BY v.version_number DESC, t.created_at ASC
        LIMIT 1;
        """
    ).fetchone()
    default_template_id = tmpl_row[0] if tmpl_row else None
    default_template_version_id = tmpl_row[1] if tmpl_row else None

    # Optional knowledge source discovery (savepoint-isolated if table absent).
    knowledge_by_dept: dict[uuid.UUID, list[str]] = {}
    try:
        with conn.transaction():
            k_rows = conn.execute(
                """
                SELECT department_id, title
                FROM app.department_knowledge_documents
                WHERE is_active = true
                ORDER BY title;
                """
            ).fetchall()
            for dept_id, title in k_rows:
                knowledge_by_dept.setdefault(dept_id, []).append(str(title)[:120])
    except Exception:
        pass

    default_provider, default_model = resolve_runtime_provider_and_model(settings)
    return OnboardingReferenceBundle(
        policy_snapshot_id=snapshot_id,
        policy_version=version_tag,
        departments=departments,
        jurisdictions=jurisdictions,
        categories=categories,
        local_rules=local_rules,
        existing_employees=existing_employees,
        default_template_id=default_template_id,
        default_template_version_id=default_template_version_id,
        default_provider=default_provider,
        default_model=default_model,
        sla_days_by_category=sla_days_by_category,
        identity_hiding_category_ids=identity_hiding_category_ids,
        knowledge_sources_by_dept=knowledge_by_dept,
        data_source="database",
    )


def _proposal_fingerprint(payload: dict[str, Any]) -> str:
    canonical = json.dumps(payload, sort_keys=True, default=str)
    return hashlib.sha256(canonical.encode("utf-8")).hexdigest()[:24]


def _build_department_instructions(
    *,
    dept: DepartmentReferenceOption,
    policy_version: str,
    policy_snapshot_id: str,
    base_cats: list[CategoryPolicySummary],
    override_rules: list[LocalRuleRef],
    sensitive_cats: list[str],
    identity_hiding_cats: list[str],
    review_required_rules: list[str],
    knowledge_titles: list[str],
    sla_days_by_category: dict[str, int],
) -> str:
    cat_summary = (
        ", ".join(
            f"{c.category_id} ({c.category_name}, "
            f"SLA {sla_days_by_category.get(c.category_id, 7)}d)"
            for c in base_cats
        )
        or "local-rule overrides only"
    )
    override_summary = (
        ", ".join(f"{r.category_id}@{r.taluka_name}({r.sla_days}d)" for r in override_rules[:12])
        or "none"
    )
    extra_overrides = (
        f" (+{len(override_rules) - 12} more)" if len(override_rules) > 12 else ""
    )
    kb_summary = ", ".join(knowledge_titles[:5]) if knowledge_titles else "canonical policy catalog"
    exempt_note = (
        " This department operates under 24x7 emergency/exempt coverage rules."
        if dept.is_exempt_24x7
        else ""
    )
    return (
        f"You are the Department AI Coordinator for {dept.department_name} "
        f"({dept.source_department_id}) under active policy snapshot "
        f"{policy_version} ({policy_snapshot_id}).{exempt_note} "
        f"Scope: {dept.service_scope or 'Authorized municipal/district civic grievances'}. "
        f"Authorized base categories: {cat_summary}. "
        f"Local taluka override rules routed here ({len(override_rules)}): "
        f"{override_summary}{extra_overrides}. "
        f"Review-required local rules: {', '.join(review_required_rules[:10]) or 'none'}. "
        f"Knowledge references: {kb_summary}. "
        f"Safety rules: Never override canonical effective policy, invent contractors or "
        f"recipients, skip required evidence, or auto-reject grievances. "
        f"Sensitive categories requiring strict human review: "
        f"{', '.join(sensitive_cats) or 'none'}. "
        f"Identity-hiding categories requiring strict redaction: "
        f"{', '.join(identity_hiding_cats) or 'none'}."
    )


def build_onboarding_preview_from_bundle(
    bundle: OnboardingReferenceBundle,
) -> dict[str, Any]:
    """Generate deterministic, validated CREATE/DIFF/NOOP proposals for every department.

    Strictly pure and read-only: NEVER writes to any database.
    """
    jur_map = {j.id: j for j in bundle.jurisdictions}
    taluka_names = sorted(
        {j.name for j in bundle.jurisdictions if j.jurisdiction_level == "TALUKA"}
    )
    grants = default_tool_grants()
    escalation = default_escalation_policy()
    expected_tools = tuple(sorted(g.tool_name for g in grants))
    expected_caps = tuple(
        sorted(str(c) for c in DEFAULT_ONBOARDING_CAPABILITIES if c in CAPABILITY_CATALOG)
    )

    entries: list[dict[str, Any]] = []
    for dept in sorted(bundle.departments, key=lambda d: d.source_department_id):
        base_cats = sorted(
            (c for c in bundle.categories if c.responsible_department_id == dept.id),
            key=lambda c: c.category_id,
        )
        override_rules = sorted(
            (r for r in bundle.local_rules if r.department_id == dept.id),
            key=lambda r: (r.category_id, r.taluka_name),
        )
        sensitive_cats = sorted(c.category_id for c in base_cats if c.sensitive)
        identity_hiding_cats = sorted(
            c.category_id
            for c in base_cats
            if c.category_id in bundle.identity_hiding_category_ids
        )
        review_required_rules = sorted(
            f"{r.category_id}@{r.taluka_name}" for r in override_rules if r.require_review
        )
        kb_titles = list(bundle.knowledge_sources_by_dept.get(dept.id, []))

        raw_name = f"{dept.department_name} AI Coordinator"
        employee_name, _name_issues = sanitize_single_line_name(raw_name[:100])
        purpose = (
            f"Coordinate {dept.department_name} ({dept.source_department_id}) grievance triage, "
            f"policy lookups, SLA monitoring, and evidence-checked proposals under "
            f"{bundle.policy_version} ({len(base_cats)} base categories, "
            f"{len(override_rules)} local taluka overrides)."
        )[:1000]
        instructions = _build_department_instructions(
            dept=dept,
            policy_version=bundle.policy_version,
            policy_snapshot_id=bundle.policy_snapshot_id,
            base_cats=base_cats,
            override_rules=override_rules,
            sensitive_cats=sensitive_cats,
            identity_hiding_cats=identity_hiding_cats,
            review_required_rules=review_required_rules,
            knowledge_titles=kb_titles,
            sla_days_by_category=bundle.sla_days_by_category,
        )

        cur = bundle.existing_employees.get(dept.id)
        draft = DepartmentEmployeeDraftInput(
            department_id=dept.id,
            template_id=bundle.default_template_id,
            template_version_id=bundle.default_template_version_id,
            employee_name=employee_name,
            purpose=purpose,
            instructions=instructions,
            model_provider=bundle.default_provider,  # type: ignore[arg-type]
            model_name=bundle.default_model,
            temperature=0.2,
            scope_mode="department_all",
            jurisdiction_ids=[],
            enabled_capabilities=[
                c for c in DEFAULT_ONBOARDING_CAPABILITIES if c in CAPABILITY_CATALOG
            ],
            tool_grants=grants,
            connector_bindings=[],
            operational_limits=DEFAULT_OPERATIONAL_LIMITS,
            escalation_policy=escalation,
            status="draft",
            expected_draft_version=cur.draft_version if cur else None,
        )
        validation = validate_department_employee_draft(
            draft,
            department=dept,
            all_jurisdictions=jur_map,
            category_policies=bundle.categories,
        )

        if cur is None:
            action = "CREATE"
            diff_fields: list[str] = []
        else:
            diff_fields = []
            if cur.status != "active" or cur.published_revision_id is None:
                diff_fields.append("status_or_published")
            if cur.model_provider != draft.model_provider:
                diff_fields.append("model_provider")
            if cur.model_name != draft.model_name:
                diff_fields.append("model_name")
            if cur.instructions.strip() != draft.instructions.strip():
                diff_fields.append("instructions")
            if cur.tool_names != expected_tools:
                diff_fields.append("tool_grants")
            if cur.enabled_capabilities != expected_caps:
                diff_fields.append("enabled_capabilities")
            cur_limits = {
                k: cur.operational_limits.get(k)
                for k in OperationalLimits.model_fields
            }
            exp_limits = draft.operational_limits.model_dump()
            if cur_limits != exp_limits:
                diff_fields.append("operational_limits")
            action = "DIFF" if diff_fields else "NOOP"

        proposed_payload = draft.model_dump(mode="json")
        fp = _proposal_fingerprint(
            {
                "action": action,
                "snapshot_id": bundle.policy_snapshot_id,
                "department_id": str(dept.id),
                "draft": proposed_payload,
            }
        )
        entries.append(
            {
                "action": action,
                "diff_fields": diff_fields,
                "idempotency_key": fp,
                "department_id": str(dept.id),
                "source_department_id": dept.source_department_id,
                "department_name": dept.department_name,
                "policy_version": bundle.policy_version,
                "policy_snapshot_id": bundle.policy_snapshot_id,
                "base_category_ids": [c.category_id for c in base_cats],
                "local_rule_override_count": len(override_rules),
                "local_rule_examples": [
                    f"{r.category_id}@{r.taluka_name}" for r in override_rules[:10]
                ],
                "review_required_local_rules": review_required_rules,
                "sensitive_categories": sensitive_cats,
                "identity_hiding_categories": identity_hiding_cats,
                "taluka_scope_count": len(taluka_names),
                "knowledge_sources": kb_titles,
                "template_bound": bundle.default_template_version_id is not None,
                "base_draft_version": cur.draft_version if cur else None,
                "previous_revision": cur.published_revision_number if cur else None,
                "validation_valid": validation.valid,
                "publish_ready": validation.publish_ready,
                "validation_errors": [e.model_dump(mode="json") for e in validation.errors],
                "validation_warnings": [w.model_dump(mode="json") for w in validation.warnings],
                "draft": proposed_payload,
            }
        )

    return {
        "dry_run": True,
        "auto_publish": False,
        "data_source": bundle.data_source,
        "policy_version": bundle.policy_version,
        "policy_snapshot_id": bundle.policy_snapshot_id,
        "department_count": len(entries),
        "summary": {
            "create": sum(1 for e in entries if e["action"] == "CREATE"),
            "diff": sum(1 for e in entries if e["action"] == "DIFF"),
            "noop": sum(1 for e in entries if e["action"] == "NOOP"),
            "invalid": sum(1 for e in entries if not e["validation_valid"]),
        },
        "departments": entries,
    }


def preview_onboarding_from_db(
    actor: AuthenticatedCitizen, settings: Settings
) -> dict[str, Any]:
    """Read-only preview from active DB policy snapshot (platform admin only)."""
    scope = repo.resolve_scope(actor, settings)
    if not scope.is_platform_admin:
        raise HTTPException(
            403, "Only a platform administrator can preview employee onboarding proposals."
        )
    with open_backend_service_transaction(settings) as conn:
        bundle = load_db_onboarding_bundle(conn, settings)
    return build_onboarding_preview_from_bundle(bundle)


def _fold_onboarding_proposals(rows: list[dict[str, Any]]) -> dict[str, dict[str, Any]]:
    state: dict[str, dict[str, Any]] = {}
    for row in rows:
        key = str(row["correlation_id"])
        payload = row["safe_payload"] or {}
        if row["event_type"] == PROPOSAL_CREATED:
            state[key] = {
                **payload,
                "proposal_id": key,
                "proposed_at": row["occurred_at"].isoformat()
                if hasattr(row["occurred_at"], "isoformat")
                else str(row["occurred_at"]),
                "status": "PENDING",
            }
        elif key in state:
            if row["event_type"] == PROPOSAL_PUBLISHING:
                state[key]["status"] = "PUBLISHING"
                continue
            status_map = {
                PROPOSAL_APPROVED: "APPROVED",
                PROPOSAL_REJECTED: "REJECTED",
                PROPOSAL_FAILED: "FAILED",
            }
            if row["event_type"] in status_map:
                state[key]["status"] = status_map[row["event_type"]]
                state[key]["decided_at"] = (
                    row["occurred_at"].isoformat()
                    if hasattr(row["occurred_at"], "isoformat")
                    else str(row["occurred_at"])
                )
                state[key]["decision_note"] = payload.get("note")
                if payload.get("published_revision") is not None:
                    state[key]["published_revision"] = payload["published_revision"]
                if payload.get("error"):
                    state[key]["error"] = payload["error"]
    return state


def list_onboarding_proposals(
    actor: AuthenticatedCitizen, settings: Settings
) -> dict[str, Any]:
    scope = repo.resolve_scope(actor, settings)
    if not scope.is_platform_admin:
        raise HTTPException(
            403, "Only a platform administrator can view employee onboarding proposals."
        )
    with open_backend_service_transaction(settings) as conn:
        rows = repo.load_manager_events(conn, ONBOARDING_EVENT_FAMILY)
        bundle = load_db_onboarding_bundle(conn, settings)
    folded = _fold_onboarding_proposals(rows)
    items = sorted(
        folded.values(),
        key=lambda p: (
            p.get("status") != "PENDING",
            str(p.get("source_department_id") or ""),
        ),
    )
    return {
        "policy_version": bundle.policy_version,
        "policy_snapshot_id": bundle.policy_snapshot_id,
        "items": items,
        "total": len(items),
        "pending_count": sum(1 for i in items if i.get("status") == "PENDING"),
    }


def propose_onboarding(
    actor: AuthenticatedCitizen,
    settings: Settings,
    *,
    reason: str = "Manager V4 onboarding proposal from active DB policy snapshot",
    department_ids: list[str] | None = None,
) -> dict[str, Any]:
    """Create reviewable CREATE/DIFF proposals in the manager event ledger (never publishes)."""
    scope = repo.resolve_scope(actor, settings)
    if not scope.is_platform_admin:
        raise HTTPException(
            403, "Only a platform administrator can generate employee onboarding proposals."
        )
    note = redact_text(reason, max_len=300)
    filter_set = {d.strip() for d in (department_ids or []) if d.strip()}
    created: list[dict[str, Any]] = []
    skipped_noop = 0
    deduped = 0
    blocked_invalid = 0

    with open_backend_service_transaction(settings, actor_user_id=actor.user_id) as conn:
        repo.lock_ledger(conn)
        bundle = load_db_onboarding_bundle(conn, settings)
        preview = build_onboarding_preview_from_bundle(bundle)
        existing_rows = repo.load_manager_events(conn, ONBOARDING_EVENT_FAMILY)
        folded = _fold_onboarding_proposals(existing_rows)
        pending_by_key = {
            str(p.get("idempotency_key")): p
            for p in folded.values()
            if p.get("status") == "PENDING" and p.get("idempotency_key")
        }

        for entry in preview["departments"]:
            if filter_set and (
                entry["department_id"] not in filter_set
                and entry["source_department_id"] not in filter_set
            ):
                continue
            if entry["action"] == "NOOP":
                skipped_noop += 1
                continue
            if not entry["validation_valid"]:
                blocked_invalid += 1
                continue
            idem_key = entry["idempotency_key"]
            if idem_key in pending_by_key:
                deduped += 1
                continue
            proposal_id = uuid.uuid4()
            payload = {
                "proposal_kind": "onboarding",
                "action": entry["action"],
                "idempotency_key": idem_key,
                "department_id": entry["department_id"],
                "source_department_id": entry["source_department_id"],
                "department_name": entry["department_name"],
                "policy_version": entry["policy_version"],
                "policy_snapshot_id": entry["policy_snapshot_id"],
                "diff_fields": entry["diff_fields"],
                "base_category_ids": entry["base_category_ids"],
                "local_rule_override_count": entry["local_rule_override_count"],
                "sensitive_categories": entry["sensitive_categories"],
                "identity_hiding_categories": entry["identity_hiding_categories"],
                "base_draft_version": entry["base_draft_version"],
                "previous_revision": entry["previous_revision"],
                "validation_warnings": entry["validation_warnings"],
                "draft": entry["draft"],
                "note": note,
                "outcome": "PENDING",
            }
            audit_ref = record_audit_event(
                conn,
                AuditEventInput(
                    actor_user_id=actor.user_id,
                    actor_kind="admin",
                    action="manager_onboarding.proposed",
                    target_table="app.department_agents",
                    target_id=entry["department_id"],
                    policy_version=ONBOARDING_POLICY_VERSION,
                    outcome="SUCCEEDED",
                    safe_metadata={
                        "proposal_id": str(proposal_id),
                        "onboarding_action": entry["action"],
                        "policy_snapshot_id": entry["policy_snapshot_id"],
                        "source_department_id": entry["source_department_id"],
                    },
                ),
            )
            payload["audit_reference"] = str(audit_ref) if audit_ref else None
            repo.append_manager_event(
                conn,
                PROPOSAL_CREATED,
                proposal_id,
                payload,
                actor_kind="admin",
                actor_id=str(actor.user_id),
            )
            created.append(
                {
                    "proposal_id": str(proposal_id),
                    "action": entry["action"],
                    "source_department_id": entry["source_department_id"],
                    "department_name": entry["department_name"],
                    "status": "PENDING",
                }
            )

    return {
        "policy_version": preview["policy_version"],
        "policy_snapshot_id": preview["policy_snapshot_id"],
        "created_count": len(created),
        "deduped_existing_pending": deduped,
        "skipped_noop": skipped_noop,
        "blocked_invalid": blocked_invalid,
        "created": created,
    }


def decide_onboarding_proposal(
    actor: AuthenticatedCitizen,
    settings: Settings,
    service: DepartmentAiService,
    proposal_id: uuid.UUID,
    *,
    decision: str,
    reason: str,
) -> dict[str, Any]:
    """Approve or reject one onboarding proposal with stale-policy and version fencing."""
    scope = repo.resolve_scope(actor, settings)
    if not scope.is_platform_admin:
        raise HTTPException(
            403, "Only a platform administrator can approve or reject onboarding proposals."
        )
    if decision not in {"approve", "reject"}:
        raise HTTPException(422, "Decision must be 'approve' or 'reject'.")
    note = redact_text(reason, max_len=240)

    # Phase 1: Atomically lock ledger, validate state/policy/version fences, and claim decision.
    with open_backend_service_transaction(settings, actor_user_id=actor.user_id) as conn:
        repo.lock_ledger(conn)
        rows = repo.load_manager_events(
            conn, ONBOARDING_EVENT_FAMILY, correlation_id=proposal_id
        )
        bundle = load_db_onboarding_bundle(conn, settings)
        item = _fold_onboarding_proposals(rows).get(str(proposal_id))
        if item is None:
            raise HTTPException(404, "Onboarding proposal not found.")
        cur_status = str(item.get("status") or "")
        if decision == "reject":
            if cur_status not in {"PENDING", "FAILED"}:
                raise HTTPException(
                    409,
                    f"Proposal is already {cur_status.lower()} (idempotent rejection).",
                )
            dept_id = uuid.UUID(str(item["department_id"]))
            repo.append_manager_event(
                conn,
                PROPOSAL_REJECTED,
                proposal_id,
                {"department_id": str(dept_id), "note": note, "outcome": "REJECTED"},
                actor_kind="admin",
                actor_id=str(actor.user_id),
            )
            return {
                "proposal_id": str(proposal_id),
                "source_department_id": item.get("source_department_id"),
                "status": "REJECTED",
            }

        if cur_status not in {"PENDING", "FAILED"}:
            raise HTTPException(
                409,
                f"Proposal is already {cur_status.lower()} (idempotent rejection).",
            )

        dept_id = uuid.UUID(str(item["department_id"]))
        # Stale policy fence: reject if active DB policy snapshot changed since proposal creation.
        if str(item.get("policy_snapshot_id")) != bundle.policy_snapshot_id:
            raise HTTPException(
                409,
                "STALE_POLICY_SNAPSHOT: Active policy snapshot changed since proposal creation. "
                "Regenerate proposals before approving.",
            )

        # Version / silent-overwrite fence against live employee state.
        current_emp = bundle.existing_employees.get(dept_id)
        action = str(item.get("action") or "CREATE")
        resume_unpublished_draft = False
        if action == "CREATE" and current_emp is not None:
            # Recover partial save/publish ONLY when prior draft matches & is unpublished.
            if (
                cur_status == "FAILED"
                and current_emp.published_revision_id is None
                and current_emp.instructions.strip()
                == str(item["draft"].get("instructions", "")).strip()
            ):
                resume_unpublished_draft = True
            else:
                raise HTTPException(
                    409,
                    "EMPLOYEE_ALREADY_EXISTS: An AI employee was created for this department after "
                    "the proposal was generated. Regenerate preview to review DIFF.",
                )
        if action == "DIFF":
            if current_emp is None:
                raise HTTPException(
                    409,
                    "EMPLOYEE_MISSING: AI employee for this DIFF proposal no longer exists.",
                )
            if item.get("base_draft_version") != current_emp.draft_version:
                raise HTTPException(
                    409,
                    "VERSION_CONFLICT: Employee draft version changed since proposal creation. "
                    "Regenerate proposals before approving.",
                )

        # Claim PUBLISHING under ledger lock so concurrent approve clicks cannot double-publish.
        repo.append_manager_event(
            conn,
            PROPOSAL_PUBLISHING,
            proposal_id,
            {"department_id": str(dept_id), "note": note, "outcome": "PUBLISHING"},
            actor_kind="admin",
            actor_id=str(actor.user_id),
        )

    try:
        if resume_unpublished_draft and current_emp is not None:
            expected_ver = current_emp.draft_version
        else:
            draft_dict = dict(item["draft"])
            if action == "DIFF":
                draft_dict["expected_draft_version"] = item["base_draft_version"]
            draft = DepartmentEmployeeDraftInput.model_validate(draft_dict)
            saved = service.save_employee_draft(actor, dept_id, draft)
            expected_ver = saved.draft_version
        published = service.publish_employee(
            actor,
            dept_id,
            PublishEmployeeRequest(
                publish_note=f"Manager onboarding {action} proposal {str(proposal_id)[:8]}: {note}"[
                    :500
                ],
                expected_draft_version=expected_ver,
            ),
        )
    except (HTTPException, ValidationError) as exc:
        err_code = exc.status_code if isinstance(exc, HTTPException) else 422
        err_msg = redact_text(
            str(exc.detail if isinstance(exc, HTTPException) else exc), max_len=240
        )
        with open_backend_service_transaction(settings, actor_user_id=actor.user_id) as conn:
            repo.lock_ledger(conn)
            repo.append_manager_event(
                conn,
                PROPOSAL_FAILED,
                proposal_id,
                {
                    "department_id": str(dept_id),
                    "note": note,
                    "outcome": "FAILED",
                    "error": f"HTTP {err_code}: {err_msg}",
                },
                actor_kind="admin",
                actor_id=str(actor.user_id),
            )
        if isinstance(exc, HTTPException):
            raise
        raise HTTPException(422, "Proposed onboarding draft failed validation.") from exc

    rev_number = published.published_revision.revision_number
    with open_backend_service_transaction(settings, actor_user_id=actor.user_id) as conn:
        repo.lock_ledger(conn)
        record_audit_event(
            conn,
            AuditEventInput(
                actor_user_id=actor.user_id,
                actor_kind="admin",
                action="manager_onboarding.approved",
                target_table="app.department_agents",
                target_id=str(dept_id),
                policy_version=ONBOARDING_POLICY_VERSION,
                outcome="SUCCEEDED",
                safe_metadata={
                    "proposal_id": str(proposal_id),
                    "published_revision": rev_number,
                    "policy_snapshot_id": bundle.policy_snapshot_id,
                },
            ),
        )
        repo.append_manager_event(
            conn,
            PROPOSAL_APPROVED,
            proposal_id,
            {
                "department_id": str(dept_id),
                "note": note,
                "outcome": "APPROVED",
                "published_revision": rev_number,
            },
            actor_kind="admin",
            actor_id=str(actor.user_id),
        )

    return {
        "proposal_id": str(proposal_id),
        "department_id": str(dept_id),
        "source_department_id": item.get("source_department_id"),
        "status": "APPROVED",
        "published_revision": rev_number,
    }


def approve_onboarding_proposals_batch(
    actor: AuthenticatedCitizen,
    settings: Settings,
    service: DepartmentAiService,
    *,
    proposal_ids: list[uuid.UUID],
    reason: str,
) -> dict[str, Any]:
    """Approve multiple onboarding proposals independently (partial-failure safe)."""
    results: list[dict[str, Any]] = []
    succeeded = 0
    failed = 0
    for pid in proposal_ids:
        try:
            res = decide_onboarding_proposal(
                actor,
                settings,
                service,
                pid,
                decision="approve",
                reason=reason,
            )
            results.append(res)
            succeeded += 1
        except HTTPException as exc:
            failed += 1
            results.append(
                {
                    "proposal_id": str(pid),
                    "status": "FAILED",
                    "http_status": exc.status_code,
                    "error": redact_text(str(exc.detail), max_len=240),
                }
            )
    return {
        "requested": len(proposal_ids),
        "succeeded": succeeded,
        "failed": failed,
        "results": results,
    }


def recover_cases_blocked_by_missing_employee(
    actor: AuthenticatedCitizen,
    settings: Settings,
    operations: DepartmentOperationsService,
    department_id: uuid.UUID,
    *,
    reason: str = "Recovering cases blocked by V4_EMPLOYEE_NOT_PUBLISHED after publish",
) -> dict[str, Any]:
    """Exactly-once recovery of eligible dead-letter cases blocked by missing employee."""
    scope = repo.resolve_scope(actor, settings)
    if not scope.is_platform_admin:
        raise HTTPException(
            403, "Only a platform administrator can trigger blocked-case recovery."
        )
    note = redact_text(reason, max_len=240)
    recovered: list[dict[str, Any]] = []
    skipped_already_recovered = 0
    errors: list[dict[str, Any]] = []

    with open_backend_service_transaction(settings, actor_user_id=actor.user_id) as conn:
        repo.lock_ledger(conn)
        agent_row = conn.execute(
            """
            SELECT id, status, active_published_revision_id
            FROM app.department_agents
            WHERE department_id = %s
            LIMIT 1;
            """,
            (department_id,),
        ).fetchone()
        if agent_row is None or str(agent_row[1]) != "active" or agent_row[2] is None:
            raise HTTPException(
                409,
                "Cannot recover blocked cases until this department has an active "
                "published AI employee.",
            )

        candidates = conn.execute(
            """
            SELECT j.id, j.grievance_id, g.tracking_ref, g.status, j.status
            FROM app.workflow_jobs j
            JOIN app.grievances g ON g.id = j.grievance_id
            WHERE g.department_id = %s
              AND j.last_error_code = 'V4_EMPLOYEE_NOT_PUBLISHED'
              AND j.status IN ('DEAD_LETTER', 'FAILED')
              AND g.status IN ('SUBMITTED', 'TRIAGE_PENDING', 'NEEDS_CLARIFICATION', 'REOPENED')
            ORDER BY j.created_at ASC;
            """,
            (department_id,),
        ).fetchall()

        already_resumed_rows = conn.execute(
            """
            SELECT safe_payload->>'job_id'
            FROM app.execution_events
            WHERE event_type = %s;
            """,
            (RECOVERY_RESUMED,),
        ).fetchall()
        already_resumed = {str(r[0]) for r in already_resumed_rows if r[0]}

    for job_id, grievance_id, tracking_ref, grievance_status, job_status in candidates:
        job_key = str(job_id)
        if job_key in already_resumed:
            skipped_already_recovered += 1
            continue
        try:
            operations.retry_job(
                actor,
                job_id,
                RetryJobRequest(
                    reason=f"Manager recovery after employee publish: {note}"[:240],
                    force=(str(job_status) == "DEAD_LETTER"),
                ),
            )
            with open_backend_service_transaction(settings, actor_user_id=actor.user_id) as conn:
                repo.lock_ledger(conn)
                repo.append_manager_event(
                    conn,
                    RECOVERY_RESUMED,
                    job_id,
                    {
                        "job_id": job_key,
                        "grievance_id": str(grievance_id),
                        "tracking_ref": str(tracking_ref),
                        "department_id": str(department_id),
                        "grievance_status": str(grievance_status),
                        "outcome": "REQUEUED",
                        "note": note,
                    },
                    actor_kind="admin",
                    actor_id=str(actor.user_id),
                )
            recovered.append(
                {
                    "job_id": job_key,
                    "grievance_id": str(grievance_id),
                    "tracking_ref": str(tracking_ref),
                }
            )
        except Exception as exc:
            errors.append(
                {
                    "job_id": job_key,
                    "tracking_ref": str(tracking_ref),
                    "error": redact_text(str(exc), max_len=200),
                }
            )

    return {
        "department_id": str(department_id),
        "eligible_found": len(candidates),
        "recovered_count": len(recovered),
        "skipped_already_recovered": skipped_already_recovered,
        "recovered": recovered,
        "errors": errors,
    }
