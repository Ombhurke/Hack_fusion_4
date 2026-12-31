"""Shared DB-backed V4 AI Employee onboarding, proposal, review/edit, approval & recovery service.

Reuses:
- Active published policy snapshot in PostgreSQL (`app.policy_snapshots`, `app.departments`,
  `app.category_master`, `app.jurisdictions`, `app.policy_local_rules`).
- Real binding/readiness tables (`app.department_knowledge_sources`, `app.agent_memory_records`,
  `app.department_mailbox_connections`, `app.field_contacts`, `app.agent_templates`).
- Existing `DepartmentAiService` validation, draft upsert, and immutable revision publishing.
- Existing `app.execution_events` (`manager.onboarding_proposal.*`, `manager.recovery.*`) ledger.
- Existing `DepartmentOperationsService.retry_job` for exactly-once recovery of cases blocked
  by `V4_EMPLOYEE_NOT_PUBLISHED`.

Safety invariants:
- Preview is strictly read-only and writes ZERO live configuration.
- Zero invented tools, templates, contacts, knowledge sources, bindings, or models.
  Missing bindings are explicitly reported as `unconfigured`.
- Deterministic policy rules remain separate from optional bounded AI recommendation text.
- Never auto-publishes, never silently overwrites an existing employee revision (e.g. D002 v1),
  and fences approvals on `policy_snapshot_id`, `base_draft_version`, `expected_proposal_version`,
  and `expected_content_sha256` so stale or edited proposals cannot publish unnoticed.
"""

from __future__ import annotations

import hashlib
import json
import logging
import uuid
from dataclasses import dataclass, field
from typing import Any

from fastapi import HTTPException
from pydantic import BaseModel, ConfigDict, Field, ValidationError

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
from app.features.department_ai.model_client import (
    DepartmentModelTransport,
    HttpxDepartmentModelTransport,
    ModelRuntimeError,
    ModelTurnMessage,
    _resolve_provider_api_key,
    resolve_runtime_provider_and_model,
)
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
    compute_config_sha256,
    sanitize_single_line_name,
    validate_department_employee_draft,
)
from app.features.operations_intelligence import repository as repo

logger = logging.getLogger("loksuno.operations_intelligence.employee_onboarding")

ONBOARDING_POLICY_VERSION = "manager-onboarding-v2"
PROPOSAL_CREATED = "manager.onboarding_proposal.created"
PROPOSAL_UPDATED = "manager.onboarding_proposal.updated"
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
    "communication.select_contact",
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
    "communication.propose",
)

DEFAULT_OPERATIONAL_LIMITS = OperationalLimits(
    max_steps_per_run=8,
    max_tool_calls_per_run=12,
    max_daily_runs=200,
    max_tokens_per_run=24576,
    timeout_seconds=90,
)

# 7 genuine specialized agent functions mapped strictly to real capabilities,
# registered TOOL_CATALOG tools, and existing V4 specialist runtime roles.
SPECIALIZED_AGENT_FUNCTIONS: tuple[dict[str, Any], ...] = (
    {
        "function_id": "intake_and_triage",
        "label": "Intake & Triage Classification",
        "capability_id": "grievance_triage",
        "v4_specialist_id": "case_intake_triage",
        "tools": ("case.get", "case.search", "copilot_summarise_case", "recommend_triage"),
        "requires_human_approval": False,
        "mutation_mode": "read_and_propose",
    },
    {
        "function_id": "policy_and_sop_lookup",
        "label": "Authoritative Policy & SOP Lookup",
        "capability_id": "policy_lookup",
        "v4_specialist_id": "policy_evaluator",
        "tools": ("copilot_retrieve_sop",),
        "requires_human_approval": False,
        "mutation_mode": "read_only",
    },
    {
        "function_id": "evidence_and_proof_review",
        "label": "Evidence & Resolution Proof Review",
        "capability_id": "evidence_review",
        "v4_specialist_id": "evidence_verification_agent",
        "tools": ("analyse_evidence", "verify_resolution"),
        "requires_human_approval": True,
        "mutation_mode": "approval_gated_verify",
    },
    {
        "function_id": "bounded_memory_and_precedent",
        "label": "Bounded Department Memory & Precedent Retrieval",
        "capability_id": "knowledge_retrieval",
        "v4_specialist_id": "case_memory_specialist",
        "tools": ("knowledge.retrieve", "history.search"),
        "requires_human_approval": False,
        "mutation_mode": "read_only_advisory",
    },
    {
        "function_id": "incident_and_cluster_detection",
        "label": "Shared Incident & Cluster Intelligence",
        "capability_id": "grievance_triage",
        "v4_specialist_id": "incident_intelligence_specialist",
        "tools": ("detect_related_incidents", "incident.propose_link"),
        "requires_human_approval": True,
        "mutation_mode": "propose_link_only",
    },
    {
        "function_id": "sla_and_escalation_monitoring",
        "label": "SLA Risk Prediction & Escalation Proposals",
        "capability_id": "sla_monitoring",
        "v4_specialist_id": "predictive_intelligence_specialist",
        "tools": ("evaluate_sla_followup", "status.propose", "assignment.propose"),
        "requires_human_approval": True,
        "mutation_mode": "approval_gated_propose",
    },
    {
        "function_id": "communication_and_contact_coordination",
        "label": "Unified Contact Selection & Outreach Proposals",
        "capability_id": "communication_drafting",
        "v4_specialist_id": "action_coordination_agent",
        "tools": ("communication.select_contact", "communication.propose", "copilot_draft_reply"),
        "requires_human_approval": True,
        "mutation_mode": "approval_gated_outreach",
    },
)

DEFAULT_MEMORY_RETRIEVAL_POLICY: dict[str, Any] = {
    "department_isolated": True,
    "max_items_per_query": 6,
    "approved_only": True,
    "include_sensitive_in_recall": False,
    "historical_advisory_only": True,
    "overrides_active_policy": False,
    "retrieval_tools": ["knowledge.retrieve", "history.search"],
}

DEFAULT_CONTACT_SCOPE_POLICY: dict[str, Any] = {
    "department_scoped_only": True,
    "jurisdiction_checked": True,
    "never_invent_contacts": True,
    "never_infer_consent": True,
    "whatsapp_requires_explicit_opt_in": True,
    "voice_requires_explicit_consent": True,
    "external_dispatch_requires_officer_approval": True,
}


def resolve_provider_readiness(settings: Settings) -> dict[str, Any]:
    """Honestly distinguish connected/enabled vs configured/disabled vs missing creds vs unknown."""
    provider, model_name = resolve_runtime_provider_and_model(settings)
    llm_has_key = provider == "local_vllm" or bool(_resolve_provider_api_key(settings, provider))
    llm_status = "configured_enabled" if llm_has_key else "enabled_missing_credentials"

    # Email
    email_mode = str(getattr(settings, "email_delivery_mode", "unknown") or "unknown").strip().lower()
    if email_mode in {"disabled", "off", "none"}:
        email_status = "configured_disabled"
    elif email_mode in {"mock", "sandbox", "dry_run", "preview"}:
        email_status = "sandbox_mode"
    elif email_mode in {"gmail", "gmail_live", "live", "smtp"}:
        email_status = "enabled_mailbox_required"
    else:
        email_status = "unknown"

    # WhatsApp
    wa_enabled = bool(getattr(settings, "whatsapp_enabled", False))
    wa_send = bool(getattr(settings, "whatsapp_send_enabled", False))
    wa_provider = str(getattr(settings, "whatsapp_provider", "unknown") or "unknown").strip().lower()
    if wa_provider == "meta_cloud":
        wa_has_creds = bool(
            (getattr(settings, "meta_whatsapp_access_token", None) or "").strip()
            and (getattr(settings, "meta_whatsapp_phone_number_id", None) or "").strip()
        )
    elif wa_provider == "twilio":
        wa_has_creds = bool(
            (getattr(settings, "twilio_account_sid", None) or "").strip()
            and (getattr(settings, "twilio_auth_token", None) or "").strip()
        )
    else:
        wa_has_creds = False
    if wa_enabled and wa_send:
        wa_status = "connected_enabled" if wa_has_creds else "enabled_missing_credentials"
    elif wa_has_creds:
        wa_status = "configured_disabled"
    elif wa_enabled and not wa_send:
        wa_status = "inbound_only_send_disabled"
    elif wa_provider in {"meta_cloud", "twilio"}:
        wa_status = "unconfigured_disabled"
    else:
        wa_status = "unknown"

    # Voice
    v_int = bool(getattr(settings, "voice_integration_enabled", False))
    v_live = bool(getattr(settings, "voice_live_calls_enabled", False))
    v_eleven = bool(
        (getattr(settings, "voice_elevenlabs_api_key", None) or "").strip()
        and (getattr(settings, "voice_elevenlabs_agent_id", None) or "").strip()
    )
    v_twilio = bool(
        (getattr(settings, "twilio_account_sid", None) or "").strip()
        and (getattr(settings, "twilio_auth_token", None) or "").strip()
        and (getattr(settings, "twilio_voice_from", None) or "").strip()
    )
    v_has_creds = v_eleven and v_twilio
    if v_int and v_live:
        voice_status = "connected_enabled" if v_has_creds else "enabled_missing_credentials"
    elif v_has_creds:
        voice_status = "configured_disabled"
    elif v_int or v_eleven or v_twilio:
        voice_status = "partially_configured_disabled"
    else:
        voice_status = "unconfigured_disabled"

    return {
        "llm": {"provider": provider, "model": model_name, "configured": llm_has_key, "status": llm_status},
        "email": {"delivery_mode": email_mode, "status": email_status},
        "whatsapp": {
            "provider": wa_provider,
            "enabled": wa_enabled,
            "send_enabled": wa_send,
            "credentials_present": wa_has_creds,
            "status": wa_status,
        },
        "voice": {
            "integration_enabled": v_int,
            "live_calls_enabled": v_live,
            "elevenlabs_configured": v_eleven,
            "twilio_voice_configured": v_twilio,
            "status": voice_status,
        },
    }


class _AiTailoringAddendum(BaseModel):
    """Strict structured output allowed from optional bounded model tailoring."""

    model_config = ConfigDict(extra="forbid")

    investigation_guidance: str = Field(min_length=20, max_length=700)
    evidence_guidance: str = Field(min_length=20, max_length=600)
    coordination_guidance: str = Field(min_length=20, max_length=600)
    proposed_rationale: str = Field(min_length=15, max_length=400)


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
class CategoryRichDetail:
    category_id: str
    category_name: str
    subcategory: str
    responsible_department_id: uuid.UUID
    sla_days: int
    sensitive: bool
    identity_hiding: bool
    auto_resolution_allowed: bool
    default_priority: str
    policy_note: str
    required_fields: tuple[str, ...]
    evidence_mode: str
    escalation_supervisor_hours: int | None
    escalation_senior_hours: int | None

    def to_dict(self) -> dict[str, Any]:
        return {
            "category_id": self.category_id,
            "category_name": self.category_name,
            "subcategory": self.subcategory,
            "sla_days": self.sla_days,
            "sensitive": self.sensitive,
            "identity_hiding": self.identity_hiding,
            "auto_resolution_allowed": self.auto_resolution_allowed,
            "default_priority": self.default_priority,
            "policy_note": self.policy_note,
            "required_fields": list(self.required_fields),
            "evidence_mode": self.evidence_mode,
            "escalation_supervisor_hours": self.escalation_supervisor_hours,
            "escalation_senior_hours": self.escalation_senior_hours,
        }


@dataclass(frozen=True)
class ExistingEmployeeState:
    department_id: uuid.UUID
    agent_id: uuid.UUID | None
    employee_name: str
    purpose: str
    status: str
    draft_version: int
    published_revision_id: uuid.UUID | None
    published_revision_number: int | None
    model_provider: str
    model_name: str
    temperature: float
    instructions: str
    operational_limits: dict[str, Any]
    tool_names: tuple[str, ...]
    tool_grants: tuple[dict[str, Any], ...]
    enabled_capabilities: tuple[str, ...]
    escalation_policy: dict[str, Any] = field(default_factory=dict)
    scope_mode: str = "department_all"
    jurisdiction_ids: tuple[uuid.UUID, ...] = ()

    def to_snapshot(self) -> dict[str, Any]:
        return {
            "department_id": str(self.department_id),
            "agent_id": str(self.agent_id) if self.agent_id else None,
            "employee_name": self.employee_name,
            "purpose": self.purpose,
            "status": self.status,
            "draft_version": self.draft_version,
            "published_revision_id": (
                str(self.published_revision_id) if self.published_revision_id else None
            ),
            "published_revision_number": self.published_revision_number,
            "model_provider": self.model_provider,
            "model_name": self.model_name,
            "temperature": self.temperature,
            "instructions": self.instructions,
            "operational_limits": dict(self.operational_limits),
            "tool_names": list(self.tool_names),
            "tool_grants": list(self.tool_grants),
            "enabled_capabilities": list(self.enabled_capabilities),
            "escalation_policy": dict(self.escalation_policy),
            "scope_mode": self.scope_mode,
            "jurisdiction_ids": [str(j) for j in self.jurisdiction_ids],
        }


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
class DepartmentBindingReadiness:
    knowledge_sources: tuple[str, ...] = ()
    memory_total: int = 0
    memory_approved: int = 0
    memory_pending: int = 0
    mailbox_status: str = "unconfigured"
    mailbox_email: str | None = None
    field_contacts_count: int = 0
    field_contacts_email_valid_count: int = 0
    field_contacts_whatsapp_opted_in_count: int = 0
    field_contacts_voice_opted_in_count: int | None = None
    field_contacts_jurisdiction_scoped_count: int = 0
    email_delivery_mode: str = "unknown"
    whatsapp_provider: str = "unknown"
    whatsapp_channel_status: str = "unconfigured_or_disabled"
    voice_channel_status: str = "unknown"
    historical_embeddings_count: int | None = None
    active_employee_missing_comm_tools: bool = False
    blocked_dead_letter_count: int = 0
    waiting_threads_count: int = 0
    template_bound: bool = False

    def to_knowledge_memory_dict(self) -> dict[str, Any]:
        if self.historical_embeddings_count is None:
            emb_status = "unknown"
        elif self.historical_embeddings_count > 0:
            emb_status = "indexed"
        else:
            emb_status = "empty"
        return {
            "knowledge_status": "configured" if self.knowledge_sources else "unconfigured",
            "knowledge_sources": list(self.knowledge_sources),
            "memory_total": self.memory_total,
            "memory_approved": self.memory_approved,
            "memory_pending": self.memory_pending,
            "historical_embeddings_status": emb_status,
            "historical_embeddings_count": self.historical_embeddings_count,
            "memory_retrieval_policy": dict(DEFAULT_MEMORY_RETRIEVAL_POLICY),
        }

    def to_communication_bindings_dict(self) -> dict[str, Any]:
        return {
            "gmail_mailbox_status": self.mailbox_status,
            "gmail_mailbox_email": self.mailbox_email,
            "email_delivery_mode": self.email_delivery_mode,
            "field_contacts_status": (
                "configured" if self.field_contacts_count > 0 else "unconfigured"
            ),
            "field_contacts_count": self.field_contacts_count,
            "field_contacts_email_valid_count": self.field_contacts_email_valid_count,
            "field_contacts_whatsapp_opted_in_count": self.field_contacts_whatsapp_opted_in_count,
            "field_contacts_voice_opted_in_count": self.field_contacts_voice_opted_in_count,
            "field_contacts_jurisdiction_scoped_count": self.field_contacts_jurisdiction_scoped_count,
            "whatsapp_provider": self.whatsapp_provider,
            "whatsapp_channel_status": self.whatsapp_channel_status,
            "voice_channel_status": self.voice_channel_status,
            "template_status": "bound" if self.template_bound else "unconfigured",
            "contact_scope_policy": dict(DEFAULT_CONTACT_SCOPE_POLICY),
        }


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
    category_details_by_id: dict[str, CategoryRichDetail] = field(default_factory=dict)
    knowledge_sources_by_dept: dict[uuid.UUID, list[str]] = field(default_factory=dict)
    bindings_by_dept: dict[uuid.UUID, DepartmentBindingReadiness] = field(default_factory=dict)
    whatsapp_runtime_enabled: bool = False
    data_source: str = "database"


def load_db_onboarding_bundle(conn: Any, settings: Settings) -> OnboardingReferenceBundle:
    """Load the active published policy snapshot and real readiness state from PostgreSQL."""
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

    dept_jur_map: dict[uuid.UUID, list[uuid.UUID]] = {}
    try:
        with conn.transaction():
            dj_rows = conn.execute(
                """
                SELECT dj.department_id, dj.jurisdiction_id
                FROM app.department_jurisdictions dj
                JOIN app.jurisdictions j ON j.id = dj.jurisdiction_id
                WHERE j.jurisdiction_level = 'TALUKA'
                ORDER BY j.name;
                """
            ).fetchall()
            for d_id, j_id in dj_rows:
                dept_jur_map.setdefault(d_id, []).append(j_id)
    except Exception:
        pass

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
            jurisdiction_ids=list(dept_jur_map.get(r[0], [])),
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
        SELECT category_id, category_name, subcategory, responsible_department_id,
               sla_days, sensitive, identity_hiding, auto_resolution_allowed,
               default_priority, policy_note, required_fields, evidence_mode,
               escalation_supervisor_hours, escalation_senior_hours
        FROM app.category_master
        ORDER BY category_id;
        """
    ).fetchall()
    categories: list[CategoryPolicySummary] = []
    category_details_by_id: dict[str, CategoryRichDetail] = {}
    sla_days_by_category: dict[str, int] = {}
    identity_hiding_category_ids_set: set[str] = set()
    for r in cat_rows:
        cid = str(r[0])
        sla_val = int(r[4] or 7)
        sens = bool(r[5])
        id_hide = bool(r[6])
        auto_ok = bool(r[7])
        req_fields_raw = r[10]
        req_fields = (
            tuple(str(x) for x in req_fields_raw)
            if isinstance(req_fields_raw, (list, tuple))
            else ()
        )
        categories.append(
            CategoryPolicySummary(
                category_id=cid,
                category_name=str(r[1]),
                responsible_department_id=r[3],
                sensitive=sens,
                auto_resolution_allowed=auto_ok,
            )
        )
        category_details_by_id[cid] = CategoryRichDetail(
            category_id=cid,
            category_name=str(r[1]),
            subcategory=str(r[2] or ""),
            responsible_department_id=r[3],
            sla_days=sla_val,
            sensitive=sens,
            identity_hiding=id_hide,
            auto_resolution_allowed=auto_ok,
            default_priority=str(r[8] or "MEDIUM"),
            policy_note=str(r[9] or ""),
            required_fields=req_fields,
            evidence_mode=str(r[11] or "officer_note"),
            escalation_supervisor_hours=int(r[12]) if r[12] is not None else None,
            escalation_senior_hours=int(r[13]) if r[13] is not None else None,
        )
        sla_days_by_category[cid] = sla_val
        if id_hide:
            identity_hiding_category_ids_set.add(cid)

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
        SELECT a.department_id, a.id, a.employee_name, a.purpose, a.status,
               a.draft_version, a.active_published_revision_id, r.revision_number,
               a.model_provider, a.model_name, a.temperature, a.instructions,
               a.operational_limits, a.enabled_capabilities, a.escalation_policy,
               a.scope_mode, a.jurisdiction_ids,
               COALESCE(
                   (
                       SELECT jsonb_agg(
                           jsonb_build_object(
                               'tool_name', t.tool_name,
                               'permission_mode', t.permission_mode,
                               'scope_patterns', t.scope_patterns,
                               'constraints', t.constraints
                           ) ORDER BY t.tool_name
                       )
                       FROM app.agent_tool_grants t
                       WHERE t.department_agent_id = a.id
                   ),
                   '[]'::jsonb
               ) AS tool_grants_json
        FROM app.department_agents a
        LEFT JOIN app.department_agent_revisions r ON r.id = a.active_published_revision_id;
        """
    ).fetchall()
    existing_employees: dict[uuid.UUID, ExistingEmployeeState] = {}
    for r in emp_rows:
        raw_grants = r[17]
        grants_list = (
            list(raw_grants)
            if isinstance(raw_grants, list)
            else (json.loads(raw_grants) if isinstance(raw_grants, str) else [])
        )
        tool_names = tuple(
            sorted(str(g.get("tool_name")) for g in grants_list if isinstance(g, dict) and g.get("tool_name"))
        )
        emp_jurs = tuple(r[16] or [])
        existing_employees[r[0]] = ExistingEmployeeState(
            department_id=r[0],
            agent_id=r[1],
            employee_name=str(r[2]),
            purpose=str(r[3] or ""),
            status=str(r[4]),
            draft_version=int(r[5]),
            published_revision_id=r[6],
            published_revision_number=int(r[7]) if r[7] is not None else None,
            model_provider=str(r[8]),
            model_name=str(r[9]),
            temperature=float(r[10] if r[10] is not None else 0.2),
            instructions=str(r[11] or ""),
            operational_limits=dict(r[12] or {}),
            enabled_capabilities=tuple(sorted(str(c) for c in (r[13] or []))),
            escalation_policy=dict(r[14] or {}),
            scope_mode=str(r[15] or "department_all"),
            jurisdiction_ids=emp_jurs,
            tool_names=tool_names,
            tool_grants=tuple(grants_list),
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

    # Real knowledge sources discovery (correct table: app.department_knowledge_sources).
    knowledge_by_dept: dict[uuid.UUID, list[str]] = {}
    try:
        with conn.transaction():
            k_rows = conn.execute(
                """
                SELECT department_id, title
                FROM app.department_knowledge_sources
                WHERE is_active = true AND revoked_at IS NULL AND deleted_at IS NULL
                ORDER BY title;
                """
            ).fetchall()
            for dept_id, title in k_rows:
                knowledge_by_dept.setdefault(dept_id, []).append(str(title)[:120])
    except Exception:
        pass

    # Real memory record counts per department (savepoint-isolated).
    mem_counts: dict[uuid.UUID, tuple[int, int, int]] = {}
    try:
        with conn.transaction():
            m_rows = conn.execute(
                """
                SELECT department_id,
                       count(*),
                       count(*) FILTER (WHERE is_approved = true AND revoked_at IS NULL),
                       count(*) FILTER (WHERE review_status = 'pending_review' AND revoked_at IS NULL)
                FROM app.agent_memory_records
                GROUP BY department_id;
                """
            ).fetchall()
            for dept_id, total_c, app_c, pend_c in m_rows:
                mem_counts[dept_id] = (int(total_c), int(app_c), int(pend_c))
    except Exception:
        pass

    # Real Gmail mailbox bindings per department (never invent!).
    mailboxes: dict[uuid.UUID, tuple[str, str | None]] = {}
    try:
        with conn.transaction():
            mb_rows = conn.execute(
                """
                SELECT department_id, status, email_address
                FROM app.department_mailbox_connections
                WHERE revoked_at IS NULL;
                """
            ).fetchall()
            for dept_id, mb_status, mb_email in mb_rows:
                mailboxes[dept_id] = (
                    str(mb_status or "unconfigured"),
                    str(mb_email) if mb_email else None,
                )
    except Exception:
        pass

    # Real active field contacts & safe contact scope breakdown per department (never invent!).
    contacts_detail: dict[uuid.UUID, tuple[int, int, int, int]] = {}
    voice_consent_counts: dict[uuid.UUID, int] | None = None
    try:
        with conn.transaction():
            fc_rows = conn.execute(
                """
                SELECT department_id,
                       count(*),
                       count(*) FILTER (WHERE email_valid = true),
                       count(*) FILTER (
                           WHERE whatsapp_phone_valid = true
                             AND whatsapp_opt_in_status = 'opted_in'
                       ),
                       count(*) FILTER (WHERE jurisdiction_id IS NOT NULL)
                FROM app.field_contacts
                WHERE is_active = true
                GROUP BY department_id;
                """
            ).fetchall()
            for dept_id, cnt, em_cnt, wa_cnt, jur_cnt in fc_rows:
                contacts_detail[dept_id] = (int(cnt), int(em_cnt), int(wa_cnt), int(jur_cnt))
    except Exception:
        pass
    try:
        with conn.transaction():
            vc_rows = conn.execute(
                """
                SELECT department_id,
                       count(*) FILTER (WHERE voice_opt_in_status = 'opted_in')
                FROM app.field_contacts
                WHERE is_active = true
                GROUP BY department_id;
                """
            ).fetchall()
            voice_consent_counts = {dept_id: int(vc) for dept_id, vc in vc_rows}
    except Exception:
        # Column absent until migration 20261230000500 is approved & applied.
        voice_consent_counts = None

    hist_emb_count: int | None = None
    try:
        with conn.transaction():
            emb_row = conn.execute("SELECT count(*) FROM app.historical_embeddings;").fetchone()
            hist_emb_count = int(emb_row[0]) if emb_row else 0
    except Exception:
        hist_emb_count = None

    v4_thread_counts: dict[str, tuple[int, int]] = {}
    try:
        with conn.transaction():
            t_rows = conn.execute(
                """
                SELECT department_code,
                       count(*) FILTER (WHERE status = 'DEAD_LETTER'),
                       count(*) FILTER (WHERE status = 'WAITING')
                FROM app.v4_workflow_threads
                GROUP BY department_code;
                """
            ).fetchall()
            for dcode, dlq_c, wait_c in t_rows:
                v4_thread_counts[str(dcode)] = (int(dlq_c), int(wait_c))
    except Exception:
        pass

    prov = resolve_provider_readiness(settings)
    wa_status_label = str(prov["whatsapp"]["status"])
    wa_enabled = wa_status_label == "connected_enabled"
    email_mode_label = str(prov["email"]["delivery_mode"])
    wa_provider_label = str(prov["whatsapp"]["provider"])
    voice_status_label = str(prov["voice"]["status"])
    bindings_by_dept: dict[uuid.UUID, DepartmentBindingReadiness] = {}
    for dept in departments:
        mb_st, mb_em = mailboxes.get(dept.id, ("unconfigured", None))
        mt, ma, mp = mem_counts.get(dept.id, (0, 0, 0))
        fc_tot, fc_em, fc_wa, fc_jur = contacts_detail.get(dept.id, (0, 0, 0, 0))
        fc_voice = (
            voice_consent_counts.get(dept.id, 0)
            if voice_consent_counts is not None
            else None
        )
        cur_emp = existing_employees.get(dept.id)
        missing_comm = bool(
            cur_emp is not None
            and cur_emp.published_revision_id is not None
            and not (
                "communication.select_contact" in cur_emp.tool_names
                and "communication.propose" in cur_emp.tool_names
            )
        )
        dlq_c, wait_c = v4_thread_counts.get(dept.source_department_id, (0, 0))
        bindings_by_dept[dept.id] = DepartmentBindingReadiness(
            knowledge_sources=tuple(knowledge_by_dept.get(dept.id, [])),
            memory_total=mt,
            memory_approved=ma,
            memory_pending=mp,
            mailbox_status=mb_st,
            mailbox_email=mb_em,
            field_contacts_count=fc_tot,
            field_contacts_email_valid_count=fc_em,
            field_contacts_whatsapp_opted_in_count=fc_wa,
            field_contacts_voice_opted_in_count=fc_voice,
            field_contacts_jurisdiction_scoped_count=fc_jur,
            email_delivery_mode=email_mode_label,
            whatsapp_provider=wa_provider_label,
            whatsapp_channel_status=wa_status_label,
            voice_channel_status=voice_status_label,
            historical_embeddings_count=hist_emb_count,
            active_employee_missing_comm_tools=missing_comm,
            blocked_dead_letter_count=dlq_c,
            waiting_threads_count=wait_c,
            template_bound=default_template_version_id is not None,
        )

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
        identity_hiding_category_ids=frozenset(identity_hiding_category_ids_set),
        category_details_by_id=category_details_by_id,
        knowledge_sources_by_dept=knowledge_by_dept,
        bindings_by_dept=bindings_by_dept,
        whatsapp_runtime_enabled=wa_enabled,
        data_source="database",
    )


def _proposal_fingerprint(payload: dict[str, Any]) -> str:
    canonical = json.dumps(payload, sort_keys=True, default=str)
    return hashlib.sha256(canonical.encode("utf-8")).hexdigest()[:24]


def _build_override_category_summaries(
    override_rules: list[LocalRuleRef],
    category_details_by_id: dict[str, CategoryRichDetail],
) -> list[dict[str, Any]]:
    """Group local taluka overrides by category and inherit ALL master category conditions."""
    grouped: dict[str, list[LocalRuleRef]] = {}
    for lr in override_rules:
        grouped.setdefault(lr.category_id, []).append(lr)

    summaries: list[dict[str, Any]] = []
    for cid in sorted(grouped):
        rules = sorted(grouped[cid], key=lambda r: r.taluka_name)
        cd = category_details_by_id.get(cid)
        sla_values = sorted({r.sla_days for r in rules})
        review_talukas = sorted(r.taluka_name for r in rules if r.require_review)
        if cd is not None:
            eff_requires_review = (
                cd.sensitive
                or cd.identity_hiding
                or not cd.auto_resolution_allowed
                or bool(review_talukas)
            )
            summaries.append(
                {
                    **cd.to_dict(),
                    "ownership": "local_override",
                    "master_sla_days": cd.sla_days,
                    "override_sla_days": sla_values,
                    "override_talukas": [r.taluka_name for r in rules],
                    "review_required_talukas": review_talukas,
                    "effective_requires_human_review": eff_requires_review,
                    "master_manual_review_only": not cd.auto_resolution_allowed,
                    "taluka_rules": [
                        {
                            "taluka_name": r.taluka_name,
                            "sla_days": r.sla_days,
                            "require_review": r.require_review,
                        }
                        for r in rules
                    ],
                }
            )
        else:
            summaries.append(
                {
                    "category_id": cid,
                    "category_name": cid,
                    "subcategory": "",
                    "ownership": "local_override",
                    "master_sla_days": None,
                    "override_sla_days": sla_values,
                    "override_talukas": [r.taluka_name for r in rules],
                    "review_required_talukas": review_talukas,
                    "effective_requires_human_review": bool(review_talukas),
                    "master_manual_review_only": False,
                    "sensitive": False,
                    "identity_hiding": False,
                    "auto_resolution_allowed": not bool(review_talukas),
                    "default_priority": "MEDIUM",
                    "policy_note": "",
                    "required_fields": [],
                    "evidence_mode": "officer_note",
                    "escalation_supervisor_hours": None,
                    "escalation_senior_hours": None,
                    "taluka_rules": [
                        {
                            "taluka_name": r.taluka_name,
                            "sla_days": r.sla_days,
                            "require_review": r.require_review,
                        }
                        for r in rules
                    ],
                }
            )
    return summaries


def _format_escalation_clock_line(
    category_id: str,
    sup_hours: int | None,
    sen_hours: int | None,
    *,
    via_override: bool = False,
) -> str:
    tag = " (local override — inherits master clock)" if via_override else ""
    sup = sup_hours if sup_hours is not None else 24
    sen = sen_hours if sen_hours is not None else 12
    return (
        f"  - {category_id}{tag}: post-trigger escalation clocks = "
        f"{sup}h supervisor / {sen}h senior after a dispute or missed deadline "
        "(starts a new timer on level advance; NEVER resets original submission date, "
        "overall case age, or prior deadlines)."
    )


def _build_tailored_instructions(
    *,
    dept: DepartmentReferenceOption,
    policy_version: str,
    policy_snapshot_id: str,
    base_cats: list[CategoryPolicySummary],
    category_details: list[CategoryRichDetail],
    override_rules: list[LocalRuleRef],
    sensitive_cats: list[str],
    identity_hiding_cats: list[str],
    review_required_rules: list[str],
    readiness: DepartmentBindingReadiness,
    sla_days_by_category: dict[str, int],
    category_details_by_id: dict[str, CategoryRichDetail] | None = None,
    authorized_taluka_names: list[str] | None = None,
    ai_addendum: _AiTailoringAddendum | None = None,
) -> tuple[str, str]:
    """Build genuinely tailored department instructions and explicit rationale.

    Deterministic policy rules ALWAYS remain authoritative and explicitly stated;
    local taluka overrides ALWAYS inherit every master category condition
    (required_fields, evidence_mode, priority, sensitive, identity_hiding,
    auto_resolution_allowed, policy_note, and post-trigger escalation_hours).
    Optional AI guidance is appended in its own clearly labeled advisory section.
    """
    detail_lines: list[str] = []
    evidence_lines: list[str] = []
    escalation_lines: list[str] = []
    req_fields_union: list[str] = []
    seen_ev_cats: set[str] = set()
    seen_esc_cats: set[str] = set()
    manual_review_only_cats: list[str] = []

    if category_details:
        for cd in category_details:
            sub = f" — {cd.subcategory}" if cd.subcategory else ""
            flags = []
            if cd.sensitive:
                flags.append("SENSITIVE")
            if cd.identity_hiding:
                flags.append("IDENTITY_HIDING")
            if not cd.auto_resolution_allowed:
                flags.append("MANUAL_REVIEW_ONLY")
                if cd.category_id not in manual_review_only_cats:
                    manual_review_only_cats.append(cd.category_id)
            flag_str = f" [{', '.join(flags)}]" if flags else ""
            req_str = ", ".join(cd.required_fields) if cd.required_fields else "standard details"
            detail_lines.append(
                f"  - {cd.category_id}: {cd.category_name}{sub} | SLA {cd.sla_days}d | "
                f"priority {cd.default_priority} | evidence={cd.evidence_mode} | "
                f"required_fields=({req_str}){flag_str}"
                + (f" | note: {cd.policy_note}" if cd.policy_note else "")
            )
            evidence_lines.append(
                f"  - {cd.category_id}: require '{cd.evidence_mode}' proof before proposing "
                "resolution via verify_resolution (never fabricate or accept claims without proof)."
            )
            seen_ev_cats.add(cd.category_id)
            escalation_lines.append(
                _format_escalation_clock_line(
                    cd.category_id, cd.escalation_supervisor_hours, cd.escalation_senior_hours
                )
            )
            seen_esc_cats.add(cd.category_id)
            for f_name in cd.required_fields:
                if f_name not in req_fields_union:
                    req_fields_union.append(f_name)
    elif base_cats:
        for c in base_cats:
            sla = sla_days_by_category.get(c.category_id, 7)
            detail_lines.append(
                f"  - {c.category_id}: {c.category_name} | SLA {sla}d"
                + (" [SENSITIVE]" if c.sensitive else "")
            )
    else:
        detail_lines.append("  - Local-rule overrides only (no base default category owned).")

    details_lookup = category_details_by_id or {cd.category_id: cd for cd in category_details}
    grouped_overrides: dict[str, list[LocalRuleRef]] = {}
    for lr in override_rules:
        grouped_overrides.setdefault(lr.category_id, []).append(lr)

    override_lines: list[str] = []
    if grouped_overrides:
        override_lines.append(
            "  Policy rule: Each local override replaces ONLY department and SLA days and may "
            "add require_review=True; it ALWAYS inherits master required_fields, evidence_mode, "
            "priority, sensitive, identity_hiding, auto_resolution_allowed=False, policy_note, "
            "and post-trigger escalation_hours (local require_review=False NEVER removes master "
            "protections)."
        )
        for cid in sorted(grouped_overrides):
            rules = sorted(grouped_overrides[cid], key=lambda r: r.taluka_name)
            cd = details_lookup.get(cid)
            taluka_items = [
                f"{r.category_id}@{r.taluka_name} (SLA {r.sla_days}d"
                + (", REVIEW_REQUIRED" if r.require_review else "")
                + ")"
                for r in rules
            ]
            if cd is not None:
                sub = f" — {cd.subcategory}" if cd.subcategory else ""
                flags: list[str] = []
                if cd.sensitive:
                    flags.append("SENSITIVE")
                if cd.identity_hiding:
                    flags.append("IDENTITY_HIDING")
                if not cd.auto_resolution_allowed:
                    flags.append("MANUAL_REVIEW_ONLY")
                    if cid not in manual_review_only_cats:
                        manual_review_only_cats.append(cid)
                flag_str = f" [{', '.join(flags)}]" if flags else ""
                req_str = ", ".join(cd.required_fields) if cd.required_fields else "standard details"
                sup_h = cd.escalation_supervisor_hours if cd.escalation_supervisor_hours is not None else 24
                sen_h = cd.escalation_senior_hours if cd.escalation_senior_hours is not None else 12
                override_lines.append(
                    f"  - {cid}: {cd.category_name}{sub} | inherited master: "
                    f"priority {cd.default_priority} | evidence={cd.evidence_mode} | "
                    f"required_fields=({req_str}) | post_trigger_escalation={sup_h}h/{sen_h}h"
                    f"{flag_str}"
                    + (f" | note: {cd.policy_note}" if cd.policy_note else "")
                )
                override_lines.append("    talukas: " + "; ".join(taluka_items))
                if cid not in seen_ev_cats:
                    evidence_lines.append(
                        f"  - {cid} (local override): require '{cd.evidence_mode}' proof before "
                        "proposing resolution via verify_resolution (never fabricate or accept "
                        "claims without proof)."
                    )
                    seen_ev_cats.add(cid)
                if cid not in seen_esc_cats:
                    escalation_lines.append(
                        _format_escalation_clock_line(
                            cid,
                            cd.escalation_supervisor_hours,
                            cd.escalation_senior_hours,
                            via_override=True,
                        )
                    )
                    seen_esc_cats.add(cid)
                for f_name in cd.required_fields:
                    if f_name not in req_fields_union:
                        req_fields_union.append(f_name)
            else:
                override_lines.append(f"  - {cid}: " + "; ".join(taluka_items))
    else:
        override_lines.append("  - None configured in active snapshot.")

    kb_line = (
        f"Configured ({len(readiness.knowledge_sources)}): "
        f"{', '.join(readiness.knowledge_sources[:5])}"
        if readiness.knowledge_sources
        else "UNCONFIGURED (0 active knowledge sources — rely on canonical policy & SOP tool)."
    )
    mem_line = (
        f"{readiness.memory_total} record(s) "
        f"({readiness.memory_approved} approved, {readiness.memory_pending} pending review)."
    )
    mailbox_line = (
        f"Connected ({readiness.mailbox_status})"
        if readiness.mailbox_status not in {"unconfigured", ""}
        else "UNCONFIGURED (do not claim email dispatch capability)."
    )
    contacts_line = (
        f"{readiness.field_contacts_count} active contact(s) "
        f"(email_valid={readiness.field_contacts_email_valid_count}, "
        f"wa_opted_in={readiness.field_contacts_whatsapp_opted_in_count}, "
        f"voice_opted_in={readiness.field_contacts_voice_opted_in_count if readiness.field_contacts_voice_opted_in_count is not None else 'schema_pending'}, "
        f"jurisdiction_scoped={readiness.field_contacts_jurisdiction_scoped_count})"
        if readiness.field_contacts_count > 0
        else "UNCONFIGURED (0 active field contacts — never invent contractor names, numbers, or consent)."
    )
    wa_line = (
        f"Connected & enabled ({readiness.whatsapp_provider})"
        if readiness.whatsapp_channel_status in {"enabled", "connected_enabled"}
        else f"UNCONFIGURED / DISABLED ({readiness.whatsapp_channel_status}; no live WhatsApp sends)."
    )
    voice_line = (
        "Connected & enabled"
        if readiness.voice_channel_status == "connected_enabled"
        else f"UNCONFIGURED / DISABLED ({readiness.voice_channel_status}; no live calls)."
    )
    coverage = "24x7 emergency/exempt coverage rules apply." if dept.is_exempt_24x7 else "Standard civic SLA calendar."

    taluka_names_list = authorized_taluka_names or []
    taluka_scope_line = (
        f"Authorized talukas ({len(taluka_names_list)}): {', '.join(taluka_names_list)}."
        if taluka_names_list
        else "Authorized talukas: scoped strictly to active local-rule jurisdictions."
    )
    sections = [
        f"ROLE & AUTHORITATIVE SCOPE\n"
        f"You are the Department AI Coordinator for {dept.department_name} "
        f"({dept.source_department_id}) operating strictly under active policy snapshot "
        f"{policy_version} ({policy_snapshot_id}). {coverage}\n"
        f"Service scope: {dept.service_scope or 'Authorized municipal/district civic grievances'}.\n"
        f"{taluka_scope_line}",
        "AUTHORIZED BASE CATEGORIES & DETERMINISTIC POLICY\n" + "\n".join(detail_lines),
        f"LOCAL TALUKA OVERRIDE RULES ROUTED TO {dept.source_department_id} "
        f"({len(override_rules)})\n" + "\n".join(override_lines),
        "INVESTIGATION & SPECIALIST WORKFLOW\n"
        "- Call case.get and copilot_summarise_case first to inspect canonical case state.\n"
        f"- Verify required intake details ({', '.join(req_fields_union) or 'category-specific fields'}) "
        "and cite gaps before proposing status changes.\n"
        "- Use history.search strictly as advisory precedent (never override active policy).\n"
        "- Use detect_related_incidents and incident.propose_link for possible shared incidents; "
        "never auto-merge ambiguous cases.\n"
        "- Use evaluate_sla_followup for proactive pre-breach alerts only (separate from "
        "post-trigger escalation_hours clocks).",
        "EVIDENCE & VERIFICATION RULES\n"
        + ("\n".join(evidence_lines) if evidence_lines else "  - Require documented officer evidence matching canonical category policy.")
        + "\n- Contractor claims alone are never verified proof. Use analyse_evidence on permitted attachments only.",
        "CONTRACTOR COORDINATION & CITIZEN CONSULTATION\n"
        f"- Gmail mailbox: {mailbox_line} (delivery_mode={readiness.email_delivery_mode})\n"
        f"- Field/contractor directory: {contacts_line}\n"
        f"- WhatsApp channel: {wa_line}\n"
        f"- Voice channel: {voice_line}\n"
        "- Always call communication.select_contact first within department and jurisdiction scope; "
        "never invent contractor names, phones, emails, or consent.\n"
        "- Propose outreach strictly via communication.propose (requires officer approval) and citizen "
        "replies via copilot_draft_reply (requires officer approval); never send unapproved external messages.\n"
        "- WhatsApp-only outreach does not require Gmail; voice calls require explicit voice consent "
        "(never inferred from WhatsApp opt-in or caller ID).",
        "KNOWLEDGE & MEMORY READINESS\n"
        f"- Department knowledge base: {kb_line}\n"
        f"- Department memory ledger: {mem_line} (bounded max {DEFAULT_MEMORY_RETRIEVAL_POLICY['max_items_per_query']} approved items/query, department-isolated).\n"
        f"- Historical embeddings index: {readiness.historical_embeddings_count if readiness.historical_embeddings_count is not None else 'unknown'} row(s).\n"
        "- Never treat unapproved pending_review memory entries or historical precedents as authoritative policy.",
        "ESCALATION, SENSITIVE & SAFETY LOCKS\n"
        "- Proactive pre-breach alerts (evaluate_sla_followup / SLA risk monitor) warn BEFORE "
        "the deadline and are separate from V4 escalation_hours.\n"
        "- Post-trigger escalation_hours (supervisor|senior, default 24|12) are separate clocks "
        "started ONLY AFTER a dispute or missed deadline to advance one level (supervisor -> "
        "senior). At the top level flag overdue cases for human intervention. Count each trigger "
        "once, NEVER reset original submission date, overall case age, or prior deadlines, and "
        "use only existing Citizen, Officer, and Admin roles (no extra portal/role).\n"
        + ("\n".join(escalation_lines) if escalation_lines else "  - Default post-trigger escalation clocks: 24h supervisor / 12h senior after dispute or missed deadline.")
        + f"\n- Sensitive categories (mandatory human review): {', '.join(sensitive_cats) or 'none'}."
        + f"\n- Identity-hiding categories (strict PII/identity redaction): {', '.join(identity_hiding_cats) or 'none'}."
        + f"\n- Manual-review-only categories (auto_resolution_allowed=False, even when local require_review=False): {', '.join(sorted(manual_review_only_cats)) or 'none'}."
        + f"\n- Local rules adding require_review=True: {', '.join(review_required_rules) or 'none'}."
        + "\n- Hard locks: Never auto-close sensitive/identity-hiding/manual-review-only cases, never auto-reject grievances (missing details require follow-up, never auto-rejection), never bypass human approval on status.propose, assignment.propose, copilot_draft_reply, verify_resolution, or communication.propose.",
    ]

    if ai_addendum is not None:
        sections.append(
            "ADVISORY TAILORED GUIDANCE (MODEL-ASSISTED; SUBORDINATE TO POLICY ABOVE)\n"
            f"- Investigation focus: {ai_addendum.investigation_guidance}\n"
            f"- Evidence checks: {ai_addendum.evidence_guidance}\n"
            f"- Coordination focus: {ai_addendum.coordination_guidance}"
        )
        rationale = ai_addendum.proposed_rationale
    else:
        rationale = (
            f"Tailored deterministically from active {policy_version} DB policy for "
            f"{dept.source_department_id}: {len(base_cats)} base category(s), "
            f"{len(override_rules)} local taluka rule(s), "
            f"{len(sensitive_cats)} sensitive, {len(identity_hiding_cats)} identity-hiding. "
            "Missing knowledge/contact/mailbox bindings explicitly marked unconfigured."
        )

    return "\n\n".join(sections), rationale


def _maybe_refine_with_model(
    *,
    dept: DepartmentReferenceOption,
    policy_version: str,
    category_details: list[CategoryRichDetail],
    override_count: int,
    readiness: DepartmentBindingReadiness,
    settings: Settings,
    transport: DepartmentModelTransport | None = None,
) -> tuple[_AiTailoringAddendum | None, str, str | None]:
    """Optional bounded model tailoring (fails closed to deterministic generation)."""
    provider, model_name = resolve_runtime_provider_and_model(settings)
    try:
        if transport is None:
            if provider != "local_vllm" and not _resolve_provider_api_key(settings, provider):
                return None, "deterministic_no_credentials", "PROVIDER_NOT_CONFIGURED"
            tx: DepartmentModelTransport = HttpxDepartmentModelTransport(settings)
        else:
            tx = transport
        system_prompt = (
            "You tailor LokSuno department AI coordinator guidance from authoritative policy data. "
            "Respond ONLY with JSON keys: investigation_guidance, evidence_guidance, "
            "coordination_guidance, proposed_rationale. Never invent contacts, URLs, emails, "
            "phone numbers, knowledge docs, or tool names. Respect unconfigured bindings honestly."
        )
        user_payload = {
            "department_code": dept.source_department_id,
            "department_name": dept.department_name,
            "service_scope": dept.service_scope,
            "policy_version": policy_version,
            "categories": [cd.to_dict() for cd in category_details],
            "local_override_count": override_count,
            "bindings": {
                **readiness.to_knowledge_memory_dict(),
                **readiness.to_communication_bindings_dict(),
            },
        }
        resp = tx.complete_turn(
            provider=provider,
            model=model_name,
            temperature=0.1,
            timeout_seconds=min(float(settings.llm_timeout_seconds or 15.0), 15.0),
            max_tokens=768,
            messages=[
                ModelTurnMessage(role="system", content=system_prompt),
                ModelTurnMessage(role="user", content=json.dumps(user_payload)),
            ],
            tools=[],
        )
        raw = (resp.text or "").strip()
        if not raw:
            raise ValueError("Empty model response.")
        if raw.startswith("```"):
            raw = raw.strip("`").removeprefix("json").strip()
        validated = _AiTailoringAddendum.model_validate(json.loads(raw))
        return validated, f"model:{provider}/{model_name}", None
    except (ModelRuntimeError, ValidationError, ValueError, TypeError, Exception) as exc:
        logger.warning("Onboarding model tailoring failed closed: %s", type(exc).__name__)
        return None, "deterministic_fallback", type(exc).__name__


def build_department_readiness_and_blockers(
    *,
    action: str,
    validation_valid: bool,
    readiness: DepartmentBindingReadiness,
    cur_employee: ExistingEmployeeState | None,
    taluka_scope_count: int,
    sensitive_cats: list[str],
    identity_hiding_cats: list[str],
    manual_review_only_cats: list[str],
) -> tuple[str, list[dict[str, str]]]:
    """Compute honest readiness tier and structured blockers from real DB & provider state."""
    blockers: list[dict[str, str]] = []
    if not validation_valid:
        blockers.append(
            {
                "code": "DRAFT_VALIDATION_FAILED",
                "severity": "blocking",
                "detail": "Generated draft failed schema or catalog validation.",
                "remediation": "Resolve validation errors before approval.",
            }
        )
    if readiness.blocked_dead_letter_count > 0 and cur_employee is None:
        blockers.append(
            {
                "code": "DEAD_LETTER_MISSING_EMPLOYEE",
                "severity": "high",
                "detail": f"{readiness.blocked_dead_letter_count} V4 thread(s) in DEAD_LETTER waiting on employee publish.",
                "remediation": "Review and publish this department pilot, then approve blocked-case recovery.",
            }
        )
    if readiness.active_employee_missing_comm_tools:
        blockers.append(
            {
                "code": "LIVE_EMPLOYEE_MISSING_COMM_TOOLS",
                "severity": "medium",
                "detail": "Published employee revision lacks communication.select_contact and/or communication.propose.",
                "remediation": "Review and approve DIFF revision via Manager to enable unified comm proposals.",
            }
        )
    if taluka_scope_count == 0:
        blockers.append(
            {
                "code": "NO_TALUKA_SCOPE_MAPPED",
                "severity": "medium",
                "detail": "No authorized taluka jurisdictions mapped for this department.",
                "remediation": "Confirm Nanded taluka scope mapping in jurisdiction hierarchy.",
            }
        )
    if readiness.field_contacts_count == 0:
        blockers.append(
            {
                "code": "NO_ACTIVE_FIELD_CONTACTS",
                "severity": "warning",
                "detail": "0 active approved contacts in app.field_contacts (no contractor outreach possible yet).",
                "remediation": "Onboard verified department-scoped contacts with explicit consent.",
            }
        )
    elif readiness.field_contacts_whatsapp_opted_in_count == 0:
        blockers.append(
            {
                "code": "NO_VERIFIED_WHATSAPP_CONSENT",
                "severity": "warning",
                "detail": "Active contacts exist but 0 have valid opted-in WhatsApp numbers.",
                "remediation": "Verify phone ownership and record explicit WhatsApp opt-in.",
            }
        )
    if readiness.field_contacts_voice_opted_in_count is None:
        blockers.append(
            {
                "code": "VOICE_CONSENT_SCHEMA_PENDING",
                "severity": "info",
                "detail": "Migration 20261230000500 is review-only; voice_opt_in_status column not yet applied.",
                "remediation": "Review and approve migration 20261230000500 before enabling voice outreach.",
            }
        )
    elif readiness.field_contacts_count > 0 and readiness.field_contacts_voice_opted_in_count == 0:
        blockers.append(
            {
                "code": "NO_VERIFIED_VOICE_CONSENT",
                "severity": "warning",
                "detail": "0 active contacts have explicit voice_opt_in_status='opted_in'.",
                "remediation": "Record explicit voice consent independently of WhatsApp.",
            }
        )
    if readiness.mailbox_status in {"unconfigured", "", "revoked"}:
        blockers.append(
            {
                "code": "MAILBOX_UNCONFIGURED",
                "severity": "warning",
                "detail": f"Department Gmail mailbox unconfigured (email_delivery_mode={readiness.email_delivery_mode}).",
                "remediation": "Connect department mailbox or use approved WhatsApp-only outreach once opted in.",
            }
        )
    if readiness.whatsapp_channel_status not in {"enabled", "connected_enabled"}:
        blockers.append(
            {
                "code": "WHATSAPP_DISABLED_OR_UNCONFIGURED",
                "severity": "info",
                "detail": f"WhatsApp channel status is '{readiness.whatsapp_channel_status}'.",
                "remediation": "Keep disabled during offline review; enable only after consent and allowlist checks.",
            }
        )
    if readiness.voice_channel_status != "connected_enabled":
        blockers.append(
            {
                "code": "VOICE_DISABLED_OR_UNCONFIGURED",
                "severity": "info",
                "detail": f"Voice channel status is '{readiness.voice_channel_status}'.",
                "remediation": "Keep disabled during offline review; require explicit consent before live calls.",
            }
        )
    if not readiness.knowledge_sources:
        blockers.append(
            {
                "code": "NO_KNOWLEDGE_SOURCES",
                "severity": "info",
                "detail": "0 active knowledge sources in app.department_knowledge_sources.",
                "remediation": "Upload department SOPs/circulars when ready; relies on canonical policy meanwhile.",
            }
        )
    if readiness.memory_approved == 0:
        blockers.append(
            {
                "code": "NO_APPROVED_MEMORY",
                "severity": "info",
                "detail": "0 approved records in app.agent_memory_records.",
                "remediation": "Approve vetted departmental memory items; pending items are excluded from recall.",
            }
        )
    if readiness.historical_embeddings_count == 0:
        blockers.append(
            {
                "code": "HISTORICAL_EMBEDDINGS_EMPTY",
                "severity": "info",
                "detail": "0 rows in app.historical_embeddings (lexical retrieval only).",
                "remediation": "Index approved historical cases when budgeted.",
            }
        )

    if not validation_valid:
        tier = "blocked_validation"
    elif action == "DIFF":
        tier = "pilot_ready_diff"
    elif readiness.blocked_dead_letter_count > 0:
        tier = "pilot_priority_create"
    elif readiness.field_contacts_count == 0 and readiness.mailbox_status in {"unconfigured", ""}:
        tier = "config_ready_bindings_pending"
    elif sensitive_cats or identity_hiding_cats or manual_review_only_cats:
        tier = "config_ready_high_governance"
    else:
        tier = "pilot_ready_create"
    return tier, blockers


def build_rollout_plan(entries: list[dict[str, Any]]) -> dict[str, Any]:
    """Build a strictly manual-approval single-pilot and staged 28-department rollout plan."""
    by_code = sorted(entries, key=lambda e: str(e.get("source_department_id") or ""))
    dlq_creates = [
        e for e in by_code
        if e.get("action") == "CREATE"
        and int((e.get("readiness_summary") or {}).get("blocked_dead_letter_count") or 0) > 0
        and e.get("validation_valid")
    ]
    live_diffs = [
        e for e in by_code
        if e.get("action") == "DIFF" and e.get("validation_valid")
    ]
    high_gov = [
        e for e in by_code
        if e.get("action") == "CREATE"
        and e not in dlq_creates
        and (
            e.get("sensitive_categories")
            or e.get("identity_hiding_categories")
            or e.get("manual_review_only_categories")
        )
    ]
    standard = [
        e for e in by_code
        if e.get("action") == "CREATE"
        and e not in dlq_creates
        and e not in high_gov
    ]
    primary_pilot_entry = (
        dlq_creates[0]
        if dlq_creates
        else (live_diffs[0] if live_diffs else (standard[0] if standard else (by_code[0] if by_code else None)))
    )
    return {
        "auto_publish": False,
        "bulk_enablement_allowed": False,
        "approval_requirement": (
            "Every department requires individual Admin review and explicit "
            "expected_proposal_version + expected_content_sha256 approval."
        ),
        "single_department_pilot": (
            {
                "source_department_id": primary_pilot_entry["source_department_id"],
                "department_name": primary_pilot_entry["department_name"],
                "action": primary_pilot_entry["action"],
                "readiness_tier": primary_pilot_entry.get("readiness_tier"),
                "reason": (
                    "Highest-urgency CREATE pilot: unblocks DEAD_LETTER V4 thread(s) after explicit review."
                    if dlq_creates
                    else "First validated department candidate for single-employee pilot."
                ),
            }
            if primary_pilot_entry
            else None
        ),
        "existing_live_diff_candidate": (
            {
                "source_department_id": live_diffs[0]["source_department_id"],
                "department_name": live_diffs[0]["department_name"],
                "action": "DIFF",
                "previous_revision": live_diffs[0].get("previous_revision"),
                "reason": "Published live employee needing reviewed DIFF to add communication.select_contact and communication.propose.",
            }
            if live_diffs
            else None
        ),
        "waves": [
            {
                "wave": 0,
                "name": "Single-Department Pilot",
                "department_codes": [primary_pilot_entry["source_department_id"]] if primary_pilot_entry else [],
                "gate": "Verify specialist receipts, policy instructions, approval gates, and recovery before Wave 1.",
            },
            {
                "wave": 1,
                "name": "Existing Live Employee DIFF Upgrades",
                "department_codes": [
                    e["source_department_id"]
                    for e in live_diffs
                    if not primary_pilot_entry or e["source_department_id"] != primary_pilot_entry["source_department_id"]
                ],
                "gate": "Confirm existing active waiting queues and revision diff before approving each revision.",
            },
            {
                "wave": 2,
                "name": "Standard Departments (Manual Review per Dept)",
                "department_codes": [e["source_department_id"] for e in standard],
                "gate": "Individually review Nanded taluka scope, limits, and missing contact/mailbox blockers.",
            },
            {
                "wave": 3,
                "name": "High-Governance Departments (Sensitive / Identity-Hiding / Manual-Review-Only)",
                "department_codes": [e["source_department_id"] for e in high_gov],
                "gate": "Confirm mandatory human review, identity redaction, and auto-close locks before publishing.",
            },
        ],
    }


def _resolve_authorized_talukas(
    dept: DepartmentReferenceOption | None,
    override_rules: list[LocalRuleRef],
    jur_map: dict[uuid.UUID, JurisdictionReferenceOption],
) -> list[JurisdictionReferenceOption]:
    """Resolve department's actual authorized talukas — NEVER return statewide catalog."""
    seen: set[uuid.UUID] = set()
    resolved: list[JurisdictionReferenceOption] = []
    if dept is not None and dept.jurisdiction_ids:
        for jid in dept.jurisdiction_ids:
            jur = jur_map.get(jid)
            if jur is not None and jur.id not in seen:
                seen.add(jur.id)
                resolved.append(jur)
    if not resolved:
        for lr in override_rules:
            if lr.jurisdiction_id is not None and lr.jurisdiction_id not in seen:
                jur = jur_map.get(lr.jurisdiction_id)
                if jur is not None:
                    seen.add(jur.id)
                    resolved.append(jur)
    resolved.sort(key=lambda j: j.name)
    return resolved


def build_onboarding_preview_from_bundle(
    bundle: OnboardingReferenceBundle,
    *,
    use_model: bool = False,
    settings: Settings | None = None,
    transport: DepartmentModelTransport | None = None,
    filter_department_ids: set[str] | None = None,
) -> dict[str, Any]:
    """Generate deterministic (or bounded model-assisted) CREATE/DIFF/NOOP proposals.

    Strictly pure and read-only: NEVER writes to any database.
    """
    jur_map = {j.id: j for j in bundle.jurisdictions}
    grants = default_tool_grants()
    escalation = default_escalation_policy()
    expected_tools = tuple(sorted(g.tool_name for g in grants))
    expected_caps = tuple(
        sorted(str(c) for c in DEFAULT_ONBOARDING_CAPABILITIES if c in CAPABILITY_CATALOG)
    )

    entries: list[dict[str, Any]] = []
    for dept in sorted(bundle.departments, key=lambda d: d.source_department_id):
        if filter_department_ids and (
            str(dept.id) not in filter_department_ids
            and dept.source_department_id not in filter_department_ids
        ):
            continue
        base_cats = sorted(
            (c for c in bundle.categories if c.responsible_department_id == dept.id),
            key=lambda c: c.category_id,
        )
        cat_details = sorted(
            (
                bundle.category_details_by_id[c.category_id]
                for c in base_cats
                if c.category_id in bundle.category_details_by_id
            ),
            key=lambda d: d.category_id,
        )
        override_rules = sorted(
            (r for r in bundle.local_rules if r.department_id == dept.id),
            key=lambda r: (r.category_id, r.taluka_name),
        )
        override_cat_ids = {r.category_id for r in override_rules}
        all_dept_cat_ids = {c.category_id for c in base_cats} | override_cat_ids
        all_cats_by_id = {c.category_id: c for c in bundle.categories}
        sensitive_cats = sorted(
            cid
            for cid in all_dept_cat_ids
            if (
                cid in bundle.category_details_by_id
                and bundle.category_details_by_id[cid].sensitive
            )
            or (cid in all_cats_by_id and all_cats_by_id[cid].sensitive)
        )
        identity_hiding_cats = sorted(
            cid
            for cid in all_dept_cat_ids
            if cid in bundle.identity_hiding_category_ids
            or (
                cid in bundle.category_details_by_id
                and bundle.category_details_by_id[cid].identity_hiding
            )
        )
        manual_review_only_cats = sorted(
            cid
            for cid in all_dept_cat_ids
            if (
                cid in bundle.category_details_by_id
                and not bundle.category_details_by_id[cid].auto_resolution_allowed
            )
            or (cid in all_cats_by_id and not all_cats_by_id[cid].auto_resolution_allowed)
        )
        local_override_category_details = _build_override_category_summaries(
            override_rules, bundle.category_details_by_id
        )
        review_required_rules = sorted(
            f"{r.category_id}@{r.taluka_name}" for r in override_rules if r.require_review
        )
        readiness = bundle.bindings_by_dept.get(
            dept.id,
            DepartmentBindingReadiness(
                knowledge_sources=tuple(bundle.knowledge_sources_by_dept.get(dept.id, [])),
                whatsapp_channel_status=(
                    "enabled" if bundle.whatsapp_runtime_enabled else "unconfigured_or_disabled"
                ),
                template_bound=bundle.default_template_version_id is not None,
            ),
        )

        ai_addendum: _AiTailoringAddendum | None = None
        gen_method = "deterministic_policy_engine"
        gen_error: str | None = None
        if use_model and settings is not None:
            ai_addendum, gen_method, gen_error = _maybe_refine_with_model(
                dept=dept,
                policy_version=bundle.policy_version,
                category_details=cat_details,
                override_count=len(override_rules),
                readiness=readiness,
                settings=settings,
                transport=transport,
            )

        authorized_jurs = _resolve_authorized_talukas(dept, override_rules, jur_map)
        authorized_taluka_names = [j.name for j in authorized_jurs]
        authorized_taluka_dicts = [
            {
                "id": str(j.id),
                "name": j.name,
                "jurisdiction_code": j.jurisdiction_code,
            }
            for j in authorized_jurs
        ]
        # Pin strictly to department's mapped authorized talukas (e.g. 16 Nanded talukas).
        if dept.jurisdiction_ids and authorized_jurs:
            scope_mode = "selected_jurisdictions"
            scope_jur_ids = [j.id for j in authorized_jurs]
        else:
            scope_mode = "department_all"
            scope_jur_ids = []

        raw_name = f"{dept.department_name} AI Coordinator"
        employee_name, _name_issues = sanitize_single_line_name(raw_name[:100])
        purpose = (
            f"Coordinate {dept.department_name} ({dept.source_department_id}) grievances under "
            f"{bundle.policy_version}: triage, evidence checks, SLA tracking, and "
            f"approval-gated proposals across {len(base_cats)} base category(s), "
            f"{len(override_rules)} local taluka rule(s), and {len(authorized_jurs)} "
            f"authorized taluka(s)."
        )[:1000]
        instructions, proposed_rationale = _build_tailored_instructions(
            dept=dept,
            policy_version=bundle.policy_version,
            policy_snapshot_id=bundle.policy_snapshot_id,
            base_cats=base_cats,
            category_details=cat_details,
            override_rules=override_rules,
            sensitive_cats=sensitive_cats,
            identity_hiding_cats=identity_hiding_cats,
            review_required_rules=review_required_rules,
            readiness=readiness,
            sla_days_by_category=bundle.sla_days_by_category,
            category_details_by_id=bundle.category_details_by_id,
            authorized_taluka_names=authorized_taluka_names,
            ai_addendum=ai_addendum,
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
            scope_mode=scope_mode,  # type: ignore[arg-type]
            jurisdiction_ids=scope_jur_ids,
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
            diff_fields = _compute_diff_against_employee(draft, cur)
            if cur.status != "active" or cur.published_revision_id is None:
                if "status_or_published" not in diff_fields:
                    diff_fields.insert(0, "status_or_published")
            action = "DIFF" if diff_fields else "NOOP"

        proposed_payload = draft.model_dump(mode="json")
        content_sha = compute_config_sha256(proposed_payload)
        fp = _proposal_fingerprint(
            {
                "action": action,
                "snapshot_id": bundle.policy_snapshot_id,
                "department_id": str(dept.id),
                "draft": proposed_payload,
            }
        )
        readiness_tier, blockers = build_department_readiness_and_blockers(
            action=action,
            validation_valid=validation.valid,
            readiness=readiness,
            cur_employee=cur,
            taluka_scope_count=len(authorized_jurs),
            sensitive_cats=sensitive_cats,
            identity_hiding_cats=identity_hiding_cats,
            manual_review_only_cats=manual_review_only_cats,
        )
        specialized_functions_list = [
            {
                **fn,
                "tools": [t for t in fn["tools"] if t in expected_tools],
                "enabled": bool(fn["capability_id"] in expected_caps),
            }
            for fn in SPECIALIZED_AGENT_FUNCTIONS
        ]
        entries.append(
            {
                "action": action,
                "diff_fields": diff_fields,
                "idempotency_key": fp,
                "content_sha256": content_sha,
                "department_id": str(dept.id),
                "source_department_id": dept.source_department_id,
                "department_name": dept.department_name,
                "service_scope": dept.service_scope or "",
                "policy_version": bundle.policy_version,
                "policy_snapshot_id": bundle.policy_snapshot_id,
                "base_category_ids": [c.category_id for c in base_cats],
                "category_details": [cd.to_dict() for cd in cat_details],
                "local_rule_override_count": len(override_rules),
                "local_rule_examples": [
                    f"{r.category_id}@{r.taluka_name}" for r in override_rules[:10]
                ],
                "local_rules_detail": [
                    {
                        "category_id": r.category_id,
                        "taluka_name": r.taluka_name,
                        "sla_days": r.sla_days,
                        "require_review": r.require_review,
                    }
                    for r in override_rules
                ],
                "review_required_local_rules": review_required_rules,
                "local_override_category_details": local_override_category_details,
                "manual_review_only_categories": manual_review_only_cats,
                "sensitive_categories": sensitive_cats,
                "identity_hiding_categories": identity_hiding_cats,
                "taluka_scope_count": len(authorized_jurs),
                "authorized_talukas": authorized_taluka_dicts,
                "knowledge_sources": list(readiness.knowledge_sources),
                "knowledge_memory": readiness.to_knowledge_memory_dict(),
                "communication_bindings": readiness.to_communication_bindings_dict(),
                "specialized_functions": specialized_functions_list,
                "specialized_functions_count": sum(1 for f in specialized_functions_list if f["enabled"]),
                "memory_retrieval_policy": dict(DEFAULT_MEMORY_RETRIEVAL_POLICY),
                "contact_scope_policy": dict(DEFAULT_CONTACT_SCOPE_POLICY),
                "readiness_tier": readiness_tier,
                "readiness_summary": {
                    "tier": readiness_tier,
                    "blocker_count": len(blockers),
                    "blocking_count": sum(1 for b in blockers if b["severity"] == "blocking"),
                    "warning_count": sum(1 for b in blockers if b["severity"] in {"high", "medium", "warning"}),
                    "blocked_dead_letter_count": readiness.blocked_dead_letter_count,
                    "waiting_threads_count": readiness.waiting_threads_count,
                    "active_employee_missing_comm_tools": readiness.active_employee_missing_comm_tools,
                },
                "blockers": blockers,
                "proposed_rationale": proposed_rationale,
                "generation_method": gen_method,
                "generation_error_code": gen_error,
                "template_bound": bundle.default_template_version_id is not None,
                "base_draft_version": cur.draft_version if cur else None,
                "previous_revision": cur.published_revision_number if cur else None,
                "current_employee_snapshot": cur.to_snapshot() if cur else None,
                "validation_valid": validation.valid,
                "publish_ready": validation.publish_ready,
                "validation_errors": [e.model_dump(mode="json") for e in validation.errors],
                "validation_warnings": [w.model_dump(mode="json") for w in validation.warnings],
                "draft": proposed_payload,
            }
        )

    provider_status = (
        resolve_provider_readiness(settings)
        if settings is not None
        else {
            "llm": {"provider": bundle.default_provider, "model": bundle.default_model, "status": "unknown"},
            "email": {"delivery_mode": "unknown", "status": "unknown"},
            "whatsapp": {
                "provider": "unknown",
                "status": "connected_enabled" if bundle.whatsapp_runtime_enabled else "unknown",
            },
            "voice": {"status": "unknown"},
        }
    )
    return {
        "dry_run": True,
        "auto_publish": False,
        "data_source": bundle.data_source,
        "policy_version": bundle.policy_version,
        "policy_snapshot_id": bundle.policy_snapshot_id,
        "department_count": len(entries),
        "provider_readiness": provider_status,
        "capabilities_summary": {
            "specialized_functions_count": len(SPECIALIZED_AGENT_FUNCTIONS),
            "enabled_runtime_tools_count": len(expected_tools),
        },
        "summary": {
            "create": sum(1 for e in entries if e["action"] == "CREATE"),
            "diff": sum(1 for e in entries if e["action"] == "DIFF"),
            "noop": sum(1 for e in entries if e["action"] == "NOOP"),
            "invalid": sum(1 for e in entries if not e["validation_valid"]),
        },
        "rollout_plan": build_rollout_plan(entries),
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
    return build_onboarding_preview_from_bundle(bundle, settings=settings)


def _fold_onboarding_proposals(rows: list[dict[str, Any]]) -> dict[str, dict[str, Any]]:
    state: dict[str, dict[str, Any]] = {}
    for row in rows:
        key = str(row["correlation_id"])
        payload = row["safe_payload"] or {}
        ts = (
            row["occurred_at"].isoformat()
            if hasattr(row["occurred_at"], "isoformat")
            else str(row["occurred_at"])
        )
        if row["event_type"] == PROPOSAL_CREATED:
            draft_dict = payload.get("draft") or {}
            state[key] = {
                **payload,
                "proposal_id": key,
                "proposal_version": int(payload.get("proposal_version") or 1),
                "content_sha256": str(
                    payload.get("content_sha256")
                    or (compute_config_sha256(draft_dict) if draft_dict else "")
                ),
                "proposed_at": ts,
                "status": "PENDING",
                "edit_history": [],
            }
        elif key in state:
            et = row["event_type"]
            if et == PROPOSAL_UPDATED:
                cur_ver = int(payload.get("proposal_version") or (state[key]["proposal_version"] + 1))
                new_draft = payload.get("draft")
                if isinstance(new_draft, dict):
                    state[key]["draft"] = new_draft
                state[key]["proposal_version"] = cur_ver
                state[key]["content_sha256"] = str(
                    payload.get("content_sha256")
                    or compute_config_sha256(state[key].get("draft") or {})
                )
                for field_key in (
                    "action",
                    "idempotency_key",
                    "validation_valid",
                    "publish_ready",
                    "validation_warnings",
                    "diff_fields",
                    "proposed_rationale",
                    "generation_method",
                    "generation_error_code",
                    "category_details",
                    "knowledge_memory",
                    "communication_bindings",
                    "specialized_functions",
                    "specialized_functions_count",
                    "memory_retrieval_policy",
                    "contact_scope_policy",
                    "readiness_tier",
                    "readiness_summary",
                    "blockers",
                    "taluka_scope_count",
                    "authorized_talukas",
                    "service_scope",
                    "base_draft_version",
                    "previous_revision",
                    "manual_edited",
                    "refresh_source",
                ):
                    if field_key in payload:
                        state[key][field_key] = payload[field_key]
                state[key]["edited_at"] = ts
                state[key]["edited_by"] = payload.get("edited_by")
                state[key]["edit_note"] = payload.get("note")
                state[key]["status"] = "PENDING"
                state[key].setdefault("edit_history", []).append(
                    {
                        "proposal_version": cur_ver,
                        "edited_at": ts,
                        "edited_by": payload.get("edited_by"),
                        "note": payload.get("note"),
                        "refresh_source": payload.get("refresh_source", "manual_edit"),
                        "content_sha256": state[key]["content_sha256"],
                    }
                )
            elif et == PROPOSAL_PUBLISHING:
                state[key]["status"] = "PUBLISHING"
            elif et in {PROPOSAL_APPROVED, PROPOSAL_REJECTED, PROPOSAL_FAILED}:
                status_map = {
                    PROPOSAL_APPROVED: "APPROVED",
                    PROPOSAL_REJECTED: "REJECTED",
                    PROPOSAL_FAILED: "FAILED",
                }
                state[key]["status"] = status_map[et]
                state[key]["decided_at"] = ts
                state[key]["decision_note"] = payload.get("note")
                if payload.get("published_revision") is not None:
                    state[key]["published_revision"] = payload["published_revision"]
                if payload.get("error"):
                    state[key]["error"] = payload["error"]
    return state


def _compute_diff_against_employee(
    draft: DepartmentEmployeeDraftInput,
    cur: ExistingEmployeeState | None,
) -> list[str]:
    if cur is None:
        return []
    diff_fields: list[str] = []
    if cur.status != "active" or cur.published_revision_id is None:
        diff_fields.append("status_or_published")
    if cur.model_provider != draft.model_provider:
        diff_fields.append("model_provider")
    if cur.model_name != draft.model_name:
        diff_fields.append("model_name")
    if cur.purpose.strip() != draft.purpose.strip():
        diff_fields.append("purpose")
    if cur.instructions.strip() != draft.instructions.strip():
        diff_fields.append("instructions")
    expected_tools = tuple(sorted(g.tool_name for g in draft.tool_grants))
    if cur.tool_names != expected_tools:
        diff_fields.append("tool_grants")
    expected_caps = tuple(sorted(str(c) for c in draft.enabled_capabilities))
    if cur.enabled_capabilities != expected_caps:
        diff_fields.append("enabled_capabilities")
    cur_limits = {k: cur.operational_limits.get(k) for k in OperationalLimits.model_fields}
    if cur_limits != draft.operational_limits.model_dump():
        diff_fields.append("operational_limits")
    if cur.scope_mode != draft.scope_mode:
        diff_fields.append("scope_mode")
    if tuple(sorted(str(j) for j in cur.jurisdiction_ids)) != tuple(
        sorted(str(j) for j in draft.jurisdiction_ids)
    ):
        diff_fields.append("jurisdiction_ids")
    return diff_fields


def _enrich_proposal_detail(
    item: dict[str, Any], bundle: OnboardingReferenceBundle
) -> dict[str, Any]:
    """Attach live DB policy details, bindings, current employee snapshot & validation preview."""
    dept_id = uuid.UUID(str(item["department_id"]))
    dept = next((d for d in bundle.departments if d.id == dept_id), None)
    jur_map = {j.id: j for j in bundle.jurisdictions}
    cur_emp = bundle.existing_employees.get(dept_id)

    base_cats = sorted(
        (c for c in bundle.categories if c.responsible_department_id == dept_id),
        key=lambda c: c.category_id,
    )
    cat_details = sorted(
        (
            bundle.category_details_by_id[c.category_id]
            for c in base_cats
            if c.category_id in bundle.category_details_by_id
        ),
        key=lambda d: d.category_id,
    )
    override_rules = sorted(
        (r for r in bundle.local_rules if r.department_id == dept_id),
        key=lambda r: (r.category_id, r.taluka_name),
    )
    local_override_category_details = _build_override_category_summaries(
        override_rules, bundle.category_details_by_id
    )
    readiness = bundle.bindings_by_dept.get(
        dept_id,
        DepartmentBindingReadiness(
            knowledge_sources=tuple(bundle.knowledge_sources_by_dept.get(dept_id, [])),
            whatsapp_channel_status=(
                "enabled" if bundle.whatsapp_runtime_enabled else "unconfigured_or_disabled"
            ),
            template_bound=bundle.default_template_version_id is not None,
        ),
    )

    draft_dict = dict(item.get("draft") or {})
    validation_payload: dict[str, Any] | None = None
    live_diff_fields: list[str] = list(item.get("diff_fields") or [])
    if draft_dict:
        try:
            draft_obj = DepartmentEmployeeDraftInput.model_validate(draft_dict)
            val = validate_department_employee_draft(
                draft_obj,
                department=dept,
                all_jurisdictions=jur_map,
                category_policies=bundle.categories,
            )
            validation_payload = val.model_dump(mode="json")
            live_diff_fields = _compute_diff_against_employee(draft_obj, cur_emp)
        except ValidationError as exc:
            validation_payload = {
                "valid": False,
                "publish_ready": False,
                "errors": [
                    {
                        "field": ".".join(str(x) for x in err.get("loc", ())),
                        "code": "SCHEMA_ERROR",
                        "message": str(err.get("msg", "Invalid draft value")),
                        "severity": "error",
                    }
                    for err in exc.errors()
                ],
                "warnings": [],
            }

    stale_policy = str(item.get("policy_snapshot_id")) != bundle.policy_snapshot_id
    stale_employee_version = (
        item.get("action") == "DIFF"
        and (
            cur_emp is None
            or item.get("base_draft_version") != cur_emp.draft_version
        )
    ) or (item.get("action") == "CREATE" and cur_emp is not None and item.get("status") == "PENDING")

    authorized_jurs = _resolve_authorized_talukas(dept, override_rules, jur_map)
    authorized_taluka_dicts = [
        {"id": str(j.id), "name": j.name, "jurisdiction_code": j.jurisdiction_code}
        for j in authorized_jurs
    ]
    sensitive_cats = list(item.get("sensitive_categories") or [])
    identity_hiding_cats = list(item.get("identity_hiding_categories") or [])
    manual_review_only_cats = list(item.get("manual_review_only_categories") or [])
    readiness_tier, blockers = build_department_readiness_and_blockers(
        action=str(item.get("action") or "CREATE"),
        validation_valid=bool((validation_payload or {}).get("valid", item.get("validation_valid", False))),
        readiness=readiness,
        cur_employee=cur_emp,
        taluka_scope_count=len(authorized_jurs),
        sensitive_cats=sensitive_cats,
        identity_hiding_cats=identity_hiding_cats,
        manual_review_only_cats=manual_review_only_cats,
    )
    detail_out = {
        **item,
        "service_scope": dept.service_scope if dept else item.get("service_scope", ""),
        "category_details": (
            [cd.to_dict() for cd in cat_details]
            if cat_details
            else item.get("category_details", [])
        ),
        "local_rules_detail": [
            {
                "category_id": r.category_id,
                "taluka_name": r.taluka_name,
                "sla_days": r.sla_days,
                "require_review": r.require_review,
            }
            for r in override_rules
        ],
        "local_override_category_details": local_override_category_details,
        "taluka_scope_count": len(authorized_jurs),
        "authorized_talukas": authorized_taluka_dicts,
        "knowledge_memory": readiness.to_knowledge_memory_dict(),
        "communication_bindings": readiness.to_communication_bindings_dict(),
        "specialized_functions": item.get("specialized_functions") or [
            {**fn, "tools": list(fn["tools"]), "enabled": True} for fn in SPECIALIZED_AGENT_FUNCTIONS
        ],
        "memory_retrieval_policy": dict(DEFAULT_MEMORY_RETRIEVAL_POLICY),
        "contact_scope_policy": dict(DEFAULT_CONTACT_SCOPE_POLICY),
        "readiness_tier": readiness_tier,
        "blockers": blockers,
        "current_employee_snapshot": cur_emp.to_snapshot() if cur_emp else None,
        "live_diff_fields": live_diff_fields,
        "validation": validation_payload,
        "stale_policy": stale_policy,
        "stale_employee_version": stale_employee_version,
        "active_policy_version": bundle.policy_version,
        "active_policy_snapshot_id": bundle.policy_snapshot_id,
    }
    from app.features.operations_intelligence.manager_ui_blocks import build_config_diff_card

    detail_out["config_diff_card"] = build_config_diff_card(detail_out).model_dump(mode="json")
    return detail_out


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


def get_onboarding_proposal_detail(
    actor: AuthenticatedCitizen, settings: Settings, proposal_id: uuid.UUID
) -> dict[str, Any]:
    """Return full real stored proposal values, live employee comparison & server validation."""
    scope = repo.resolve_scope(actor, settings)
    if not scope.is_platform_admin:
        raise HTTPException(
            403, "Only a platform administrator can view employee onboarding proposals."
        )
    with open_backend_service_transaction(settings) as conn:
        rows = repo.load_manager_events(
            conn, ONBOARDING_EVENT_FAMILY, correlation_id=proposal_id
        )
        bundle = load_db_onboarding_bundle(conn, settings)
    item = _fold_onboarding_proposals(rows).get(str(proposal_id))
    if item is None:
        raise HTTPException(404, "Onboarding proposal not found.")
    return _enrich_proposal_detail(item, bundle)


def update_onboarding_proposal_draft(
    actor: AuthenticatedCitizen,
    settings: Settings,
    proposal_id: uuid.UUID,
    *,
    draft_input: DepartmentEmployeeDraftInput,
    expected_proposal_version: int,
    edit_note: str,
) -> dict[str, Any]:
    """Save validated edits to a PENDING/FAILED onboarding proposal with optimistic locking."""
    scope = repo.resolve_scope(actor, settings)
    if not scope.is_platform_admin:
        raise HTTPException(
            403, "Only a platform administrator can edit employee onboarding proposals."
        )
    note = redact_text(edit_note, max_len=240)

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
        if cur_status not in {"PENDING", "FAILED"}:
            raise HTTPException(
                409,
                f"Cannot edit proposal in status '{cur_status}'. Only pending or failed proposals can be edited.",
            )
        cur_ver = int(item.get("proposal_version") or 1)
        if expected_proposal_version != cur_ver:
            raise HTTPException(
                409,
                f"PROPOSAL_VERSION_CONFLICT: expected v{expected_proposal_version}, current is v{cur_ver}. "
                "Reload the proposal before saving edits.",
            )
        dept_id = uuid.UUID(str(item["department_id"]))
        if draft_input.department_id != dept_id:
            raise HTTPException(
                422, "Edited draft department_id must match the proposal department_id."
            )
        dept = next((d for d in bundle.departments if d.id == dept_id), None)
        jur_map = {j.id: j for j in bundle.jurisdictions}
        val = validate_department_employee_draft(
            draft_input,
            department=dept,
            all_jurisdictions=jur_map,
            category_policies=bundle.categories,
        )
        if not val.valid:
            raise HTTPException(
                status_code=422,
                detail={
                    "message": "Edited proposal failed validation and was not saved.",
                    "errors": [e.model_dump(mode="json") for e in val.errors],
                },
            )
        next_ver = cur_ver + 1
        draft_payload = draft_input.model_dump(mode="json")
        new_sha = compute_config_sha256(draft_payload)
        cur_emp = bundle.existing_employees.get(dept_id)
        diff_fields = _compute_diff_against_employee(draft_input, cur_emp)

        audit_ref = record_audit_event(
            conn,
            AuditEventInput(
                actor_user_id=actor.user_id,
                actor_kind="admin",
                action="manager_onboarding.edited",
                target_table="app.department_agents",
                target_id=str(dept_id),
                policy_version=ONBOARDING_POLICY_VERSION,
                outcome="SUCCEEDED",
                safe_metadata={
                    "proposal_id": str(proposal_id),
                    "proposal_version": next_ver,
                    "content_sha256": new_sha,
                    "reason": note,
                },
            ),
        )
        repo.append_manager_event(
            conn,
            PROPOSAL_UPDATED,
            proposal_id,
            {
                "department_id": str(dept_id),
                "proposal_version": next_ver,
                "content_sha256": new_sha,
                "draft": draft_payload,
                "diff_fields": diff_fields,
                "validation_valid": val.valid,
                "publish_ready": val.publish_ready,
                "validation_warnings": [w.model_dump(mode="json") for w in val.warnings],
                "manual_edited": True,
                "refresh_source": "manual_edit",
                "edited_by": actor.email or str(actor.user_id),
                "note": note,
                "outcome": "EDITED",
                "audit_reference": str(audit_ref) if audit_ref else None,
            },
            actor_kind="admin",
            actor_id=str(actor.user_id),
        )
        updated_rows = repo.load_manager_events(
            conn, ONBOARDING_EVENT_FAMILY, correlation_id=proposal_id
        )
        updated_item = _fold_onboarding_proposals(updated_rows)[str(proposal_id)]
        return _enrich_proposal_detail(updated_item, bundle)


def propose_onboarding(
    actor: AuthenticatedCitizen,
    settings: Settings,
    *,
    reason: str = "Manager V4 onboarding proposal from active DB policy snapshot",
    department_ids: list[str] | None = None,
    use_model: bool = False,
    replace_manual_edits: bool = False,
    transport: DepartmentModelTransport | None = None,
) -> dict[str, Any]:
    """Create or version-refresh CREATE/DIFF proposals (at most 1 actionable per dept/snapshot).

    - Existing actionable (PENDING/FAILED) proposals are refreshed IN-PLACE via PROPOSAL_UPDATED
      (incrementing proposal_version and preserving full audit history) so no duplicate competing
      proposals exist.
    - Manually edited proposals are preserved unless `replace_manual_edits=True`.
    - Live published employees (e.g. D002 v1) are NEVER modified; only a DIFF proposal is emitted.
    - Repeated runs without changes are strictly idempotent (0 created, 0 refreshed).
    """
    scope = repo.resolve_scope(actor, settings)
    if not scope.is_platform_admin:
        raise HTTPException(
            403, "Only a platform administrator can generate employee onboarding proposals."
        )
    note = redact_text(reason, max_len=300)
    filter_set = {d.strip() for d in (department_ids or []) if d.strip()}
    created: list[dict[str, Any]] = []
    refreshed: list[dict[str, Any]] = []
    preserved_manual: list[dict[str, Any]] = []
    skipped_noop = 0
    deduped = 0
    blocked_invalid = 0

    with open_backend_service_transaction(settings, actor_user_id=actor.user_id) as conn:
        repo.lock_ledger(conn)
        bundle = load_db_onboarding_bundle(conn, settings)
        preview = build_onboarding_preview_from_bundle(
            bundle,
            use_model=use_model,
            settings=settings,
            transport=transport,
            filter_department_ids=filter_set or None,
        )
        existing_rows = repo.load_manager_events(conn, ONBOARDING_EVENT_FAMILY)
        folded = _fold_onboarding_proposals(existing_rows)

        # Canonical actionable proposal per (department_id, policy_snapshot_id)
        actionable_by_dept_snap: dict[tuple[str, str], dict[str, Any]] = {}
        for prop in sorted(
            folded.values(),
            key=lambda p: (
                int(p.get("proposal_version") or 1),
                str(p.get("edited_at") or p.get("proposed_at") or ""),
            ),
        ):
            if prop.get("status") in {"PENDING", "FAILED"}:
                key = (
                    str(prop.get("department_id")),
                    str(prop.get("policy_snapshot_id")),
                )
                actionable_by_dept_snap[key] = prop

        for entry in preview["departments"]:
            if entry["action"] == "NOOP":
                skipped_noop += 1
                continue
            if not entry["validation_valid"]:
                blocked_invalid += 1
                continue

            dept_snap_key = (
                str(entry["department_id"]),
                str(entry["policy_snapshot_id"]),
            )
            existing_prop = actionable_by_dept_snap.get(dept_snap_key)

            if existing_prop is not None:
                is_manual = bool(existing_prop.get("manual_edited")) or any(
                    h.get("refresh_source", "manual_edit") == "manual_edit"
                    for h in (existing_prop.get("edit_history") or [])
                )
                if is_manual and not replace_manual_edits:
                    preserved_manual.append(
                        {
                            "proposal_id": existing_prop["proposal_id"],
                            "source_department_id": entry["source_department_id"],
                            "proposal_version": existing_prop["proposal_version"],
                        }
                    )
                    continue

                already_current = (
                    str(existing_prop.get("content_sha256") or "") == entry["content_sha256"]
                    and bool(existing_prop.get("proposed_rationale"))
                    and bool(existing_prop.get("generation_method"))
                    and existing_prop.get("taluka_scope_count") == entry["taluka_scope_count"]
                    and existing_prop.get("action") == entry["action"]
                )
                if already_current:
                    deduped += 1
                    continue

                prop_uuid = uuid.UUID(str(existing_prop["proposal_id"]))
                next_ver = int(existing_prop.get("proposal_version") or 1) + 1
                audit_ref = record_audit_event(
                    conn,
                    AuditEventInput(
                        actor_user_id=actor.user_id,
                        actor_kind="admin",
                        action="manager_onboarding.refreshed",
                        target_table="app.department_agents",
                        target_id=entry["department_id"],
                        policy_version=ONBOARDING_POLICY_VERSION,
                        outcome="SUCCEEDED",
                        safe_metadata={
                            "proposal_id": str(prop_uuid),
                            "proposal_version": next_ver,
                            "content_sha256": entry["content_sha256"],
                            "generation_method": entry["generation_method"],
                            "replaced_manual_edit": bool(is_manual and replace_manual_edits),
                        },
                    ),
                )
                repo.append_manager_event(
                    conn,
                    PROPOSAL_UPDATED,
                    prop_uuid,
                    {
                        "department_id": entry["department_id"],
                        "action": entry["action"],
                        "idempotency_key": entry["idempotency_key"],
                        "proposal_version": next_ver,
                        "content_sha256": entry["content_sha256"],
                        "draft": entry["draft"],
                        "diff_fields": entry["diff_fields"],
                        "service_scope": entry["service_scope"],
                        "category_details": entry["category_details"],
                        "knowledge_memory": entry["knowledge_memory"],
                        "communication_bindings": entry["communication_bindings"],
                        "specialized_functions": entry["specialized_functions"],
                        "specialized_functions_count": entry["specialized_functions_count"],
                        "memory_retrieval_policy": entry["memory_retrieval_policy"],
                        "contact_scope_policy": entry["contact_scope_policy"],
                        "readiness_tier": entry["readiness_tier"],
                        "readiness_summary": entry["readiness_summary"],
                        "blockers": entry["blockers"],
                        "taluka_scope_count": entry["taluka_scope_count"],
                        "authorized_talukas": entry["authorized_talukas"],
                        "proposed_rationale": entry["proposed_rationale"],
                        "generation_method": entry["generation_method"],
                        "generation_error_code": entry["generation_error_code"],
                        "base_draft_version": entry["base_draft_version"],
                        "previous_revision": entry["previous_revision"],
                        "validation_valid": entry["validation_valid"],
                        "publish_ready": entry["publish_ready"],
                        "validation_warnings": entry["validation_warnings"],
                        "manual_edited": False,
                        "refresh_source": "generator_refresh",
                        "edited_by": actor.email or str(actor.user_id),
                        "note": note,
                        "outcome": "REFRESHED",
                        "audit_reference": str(audit_ref) if audit_ref else None,
                    },
                    actor_kind="admin",
                    actor_id=str(actor.user_id),
                )
                refreshed.append(
                    {
                        "proposal_id": str(prop_uuid),
                        "proposal_version": next_ver,
                        "action": entry["action"],
                        "source_department_id": entry["source_department_id"],
                        "department_name": entry["department_name"],
                        "status": "PENDING",
                    }
                )
                continue

            proposal_id = uuid.uuid4()
            payload = {
                "proposal_kind": "onboarding",
                "proposal_version": 1,
                "action": entry["action"],
                "idempotency_key": entry["idempotency_key"],
                "content_sha256": entry["content_sha256"],
                "department_id": entry["department_id"],
                "source_department_id": entry["source_department_id"],
                "department_name": entry["department_name"],
                "service_scope": entry["service_scope"],
                "policy_version": entry["policy_version"],
                "policy_snapshot_id": entry["policy_snapshot_id"],
                "diff_fields": entry["diff_fields"],
                "base_category_ids": entry["base_category_ids"],
                "category_details": entry["category_details"],
                "local_rule_override_count": entry["local_rule_override_count"],
                "sensitive_categories": entry["sensitive_categories"],
                "identity_hiding_categories": entry["identity_hiding_categories"],
                "taluka_scope_count": entry["taluka_scope_count"],
                "authorized_talukas": entry["authorized_talukas"],
                "knowledge_memory": entry["knowledge_memory"],
                "communication_bindings": entry["communication_bindings"],
                "specialized_functions": entry["specialized_functions"],
                "specialized_functions_count": entry["specialized_functions_count"],
                "memory_retrieval_policy": entry["memory_retrieval_policy"],
                "contact_scope_policy": entry["contact_scope_policy"],
                "readiness_tier": entry["readiness_tier"],
                "readiness_summary": entry["readiness_summary"],
                "blockers": entry["blockers"],
                "proposed_rationale": entry["proposed_rationale"],
                "generation_method": entry["generation_method"],
                "generation_error_code": entry["generation_error_code"],
                "base_draft_version": entry["base_draft_version"],
                "previous_revision": entry["previous_revision"],
                "validation_valid": entry["validation_valid"],
                "publish_ready": entry["publish_ready"],
                "validation_warnings": entry["validation_warnings"],
                "manual_edited": False,
                "refresh_source": "generator_create",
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
                        "generation_method": entry["generation_method"],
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
                    "proposal_version": 1,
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
        "refreshed_count": len(refreshed),
        "preserved_manual_edits": len(preserved_manual),
        "deduped_existing_pending": deduped,
        "skipped_noop": skipped_noop,
        "blocked_invalid": blocked_invalid,
        "created": created,
        "refreshed": refreshed,
        "preserved": preserved_manual,
    }


def decide_onboarding_proposal(
    actor: AuthenticatedCitizen,
    settings: Settings,
    service: DepartmentAiService,
    proposal_id: uuid.UUID,
    *,
    decision: str,
    reason: str,
    expected_proposal_version: int | None = None,
    expected_content_sha256: str | None = None,
) -> dict[str, Any]:
    """Approve or reject one onboarding proposal with strict stale/version/SHA fencing."""
    scope = repo.resolve_scope(actor, settings)
    if not scope.is_platform_admin:
        raise HTTPException(
            403, "Only a platform administrator can approve or reject onboarding proposals."
        )
    if decision not in {"approve", "reject"}:
        raise HTTPException(422, "Decision must be 'approve' or 'reject'.")
    note = redact_text(reason, max_len=240)

    # Phase 1: Atomically lock ledger, verify every fence, validate draft, and claim decision.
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
        cur_ver = int(item.get("proposal_version") or 1)
        cur_sha = str(item.get("content_sha256") or "")

        if decision == "reject":
            if cur_status not in {"PENDING", "FAILED"}:
                raise HTTPException(
                    409,
                    f"Proposal is already {cur_status.lower()} (idempotent rejection).",
                )
            if expected_proposal_version is None or not (expected_content_sha256 or "").strip():
                raise HTTPException(
                    422,
                    "DECISION_FENCE_REQUIRED: Both expected_proposal_version and "
                    "expected_content_sha256 are required to reject or cancel a proposal.",
                )
            if expected_proposal_version != cur_ver:
                raise HTTPException(
                    409,
                    f"PROPOSAL_VERSION_CONFLICT: expected v{expected_proposal_version}, "
                    f"current is v{cur_ver}. Review the updated proposal before cancelling.",
                )
            if expected_content_sha256.strip() != cur_sha:
                raise HTTPException(
                    409,
                    "PROPOSAL_CONTENT_CHANGED: Proposal content hash changed since your review. "
                    "Review the latest version before cancelling.",
                )
            dept_id = uuid.UUID(str(item["department_id"]))
            repo.append_manager_event(
                conn,
                PROPOSAL_REJECTED,
                proposal_id,
                {
                    "department_id": str(dept_id),
                    "proposal_version": cur_ver,
                    "content_sha256": cur_sha,
                    "note": note,
                    "outcome": "REJECTED",
                },
                actor_kind="admin",
                actor_id=str(actor.user_id),
            )
            return {
                "proposal_id": str(proposal_id),
                "source_department_id": item.get("source_department_id"),
                "proposal_version": cur_ver,
                "status": "REJECTED",
            }

        if cur_status not in {"PENDING", "FAILED"}:
            raise HTTPException(
                409,
                f"Proposal is already {cur_status.lower()} (idempotent rejection).",
            )

        if expected_proposal_version is None or not (expected_content_sha256 or "").strip():
            raise HTTPException(
                422,
                "APPROVAL_FENCE_REQUIRED: Both expected_proposal_version and "
                "expected_content_sha256 are required to approve a proposal.",
            )
        if expected_proposal_version != cur_ver:
            raise HTTPException(
                409,
                f"PROPOSAL_VERSION_CONFLICT: expected v{expected_proposal_version}, "
                f"current is v{cur_ver}. Review the updated proposal before approving.",
            )
        if expected_content_sha256.strip() != cur_sha:
            raise HTTPException(
                409,
                "PROPOSAL_CONTENT_CHANGED: Proposal content hash changed since your review. "
                "Review the latest version before approving.",
            )

        dept_id = uuid.UUID(str(item["department_id"]))
        # Stale policy fence: reject if active DB policy snapshot changed since proposal creation.
        if str(item.get("policy_snapshot_id")) != bundle.policy_snapshot_id:
            raise HTTPException(
                409,
                "STALE_POLICY_SNAPSHOT: Active policy snapshot changed since proposal creation. "
                "Regenerate proposals before approving.",
            )

        # Server-side draft validation before claiming PUBLISHING.
        dept = next((d for d in bundle.departments if d.id == dept_id), None)
        jur_map = {j.id: j for j in bundle.jurisdictions}
        try:
            draft_dict = dict(item["draft"])
            action = str(item.get("action") or "CREATE")
            if action == "DIFF":
                draft_dict["expected_draft_version"] = item["base_draft_version"]
            draft_obj = DepartmentEmployeeDraftInput.model_validate(draft_dict)
        except ValidationError as exc:
            raise HTTPException(422, "Stored onboarding draft failed schema validation.") from exc
        val = validate_department_employee_draft(
            draft_obj,
            department=dept,
            all_jurisdictions=jur_map,
            category_policies=bundle.categories,
        )
        if not val.valid:
            raise HTTPException(
                status_code=422,
                detail={
                    "message": "Proposal failed validation and cannot be published.",
                    "errors": [e.model_dump(mode="json") for e in val.errors],
                },
            )

        # Version / silent-overwrite fence against live employee state.
        current_emp = bundle.existing_employees.get(dept_id)
        resume_unpublished_draft = False
        if action == "CREATE" and current_emp is not None:
            if (
                cur_status == "FAILED"
                and current_emp.published_revision_id is None
                and current_emp.instructions.strip() == draft_obj.instructions.strip()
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

        repo.append_manager_event(
            conn,
            PROPOSAL_PUBLISHING,
            proposal_id,
            {
                "department_id": str(dept_id),
                "proposal_version": cur_ver,
                "content_sha256": cur_sha,
                "note": note,
                "outcome": "PUBLISHING",
            },
            actor_kind="admin",
            actor_id=str(actor.user_id),
        )

    try:
        if resume_unpublished_draft and current_emp is not None:
            expected_ver = current_emp.draft_version
        else:
            saved = service.save_employee_draft(actor, dept_id, draft_obj)
            expected_ver = saved.draft_version
        published = service.publish_employee(
            actor,
            dept_id,
            PublishEmployeeRequest(
                publish_note=(
                    f"Manager onboarding {action} proposal {str(proposal_id)[:8]} "
                    f"v{cur_ver}: {note}"
                )[:500],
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
                    "proposal_version": cur_ver,
                    "content_sha256": cur_sha,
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
                "proposal_version": cur_ver,
                "content_sha256": cur_sha,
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
        "proposal_version": cur_ver,
        "status": "APPROVED",
        "published_revision": rev_number,
    }


def approve_onboarding_proposals_batch(
    actor: AuthenticatedCitizen,
    settings: Settings,
    service: DepartmentAiService,
    *,
    items: list[dict[str, Any]],
    reason: str,
) -> dict[str, Any]:
    """Approve multiple explicitly reviewed proposals; EVERY item requires version + SHA."""
    results: list[dict[str, Any]] = []
    succeeded = 0
    failed = 0
    for entry in items:
        pid = uuid.UUID(str(entry["proposal_id"]))
        exp_ver = entry.get("expected_proposal_version")
        exp_sha = entry.get("expected_content_sha256")
        if exp_ver is None or not str(exp_sha or "").strip():
            failed += 1
            results.append(
                {
                    "proposal_id": str(pid),
                    "status": "FAILED",
                    "http_status": 422,
                    "error": (
                        "APPROVAL_FENCE_REQUIRED: expected_proposal_version and "
                        "expected_content_sha256 are required for each item."
                    ),
                }
            )
            continue
        try:
            res = decide_onboarding_proposal(
                actor,
                settings,
                service,
                pid,
                decision="approve",
                reason=reason,
                expected_proposal_version=int(exp_ver),
                expected_content_sha256=str(exp_sha),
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
        "requested": len(items),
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
