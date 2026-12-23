"""Phase 4 Supervisor AI Coordination Service (Task Delegation Trees & Cross-Dept Guards)."""

from __future__ import annotations

import hashlib
import json
import re
import uuid
from typing import Any, Literal
from uuid import UUID

from app.core.auth import AuthenticatedCitizen
from app.core.config import Settings, get_settings
from app.features.ai_case.guardrails import redact_secrets
from app.features.department_ai.action_policy_and_execution import (
    PHASE4_TOOL_SCHEMAS,
    DelegateTaskArgs,
    Phase4Repository,
)
from app.features.department_ai.classification_repository import (
    ClassificationRepository,
    PostgresClassificationRepository,
)
from app.features.department_ai.classification_service import (
    resolve_classifier_provider_and_model,
    sanitize_safe_summary,
)
from app.features.department_ai.model_client import (
    DepartmentModelTransport,
    HttpxDepartmentModelTransport,
    ModelRuntimeError,
    ModelTurnMessage,
    ToolSchemaSpec,
)
from app.features.department_ai.phase4_repository import PostgresPhase4Repository
from app.features.department_ai.phase4_schemas import (
    AiActionApprovalRecord,
    AiTaskAssignmentRecord,
    StaffSupervisorOverviewResponse,
    SupervisorCoordinateRequest,
    SupervisorCoordinateResponse,
)
from app.features.department_ai.work_execution_service import (
    DepartmentWorkExecutionService,
    build_work_execution_service,
)

MAX_SUPERVISOR_STEPS = 6
MAX_SUPERVISOR_TOOLS = 8

ResponsibilityAssessment = Literal[
    "PRIMARY",
    "SUPPORTING",
    "NOT_RESPONSIBLE",
    "UNCERTAIN",
    "REQUIRES_INSPECTION",
]

CoordinationOutcome = Literal[
    "complete",
    "partially_complete",
    "waiting_for_approval",
    "human_review_required",
    "failed",
    "provider_error",
]

_NEGATED_CONFLICT_RE = re.compile(
    r"\b(?:no|without|zero|not\s+a)\s+(?:conflict|disagreement|dispute|overlap)\b"
    r"|कोणताही\s+वाद\s+नाही|विरोध\s+नाही|मतभेद\s+नाही"
    r"|कोई\s+विवाद\s+नहीं|कोई\s+मतभेद\s+नहीं",
    re.IGNORECASE,
)

_PRIMARY_MARKERS = (
    "primary responsible",
    "primary responsibility",
    "primary department",
    "responsibility: primary",
    "we are responsible",
    "मुख्य जबाबदारी",
    "प्राथमिक जिम्मेदारी",
)
_SUPPORTING_MARKERS = (
    "supporting role",
    "supporting department",
    "responsibility: supporting",
    "सहाय्यक भूमिका",
    "सहायक भूमिका",
)
_NOT_RESPONSIBLE_MARKERS = (
    "not our department",
    "outside our scope",
    "not responsible",
    "belongs to another",
    "responsibility: not_responsible",
    "आमच्या विभागाचा नाही",
    "जबाबदार नाही",
    "हमारे विभाग का नहीं",
    "जिम्मेदार नहीं",
)
_INSPECTION_MARKERS = (
    "requires inspection",
    "field inspection needed",
    "responsibility: requires_inspection",
    "तपासणी आवश्यक",
    "निरीक्षण आवश्यक",
)
_UNCERTAIN_MARKERS = (
    "uncertain",
    "unclear ownership",
    "responsibility: uncertain",
    "अनिश्चित",
    "स्पष्ट नहीं",
)


def parse_department_responsibility(summary: str) -> ResponsibilityAssessment:
    """Classify a department finding's responsibility assessment (structured first, EN/HI/MR)."""
    raw = (summary or "").strip()
    # D1-24: Prefer explicit structured responsibility key over free-form wording.
    struct_match = re.search(
        r'"?responsibility"?\s*[:=]\s*"?(PRIMARY|SUPPORTING|NOT_RESPONSIBLE|'
        r'UNCERTAIN|REQUIRES_INSPECTION)"?',
        raw,
        re.IGNORECASE,
    )
    if struct_match:
        return struct_match.group(1).upper()  # type: ignore[return-value]

    text = raw.lower()
    if any(m in text for m in _NOT_RESPONSIBLE_MARKERS):
        return "NOT_RESPONSIBLE"
    if any(m in text for m in _PRIMARY_MARKERS):
        return "PRIMARY"
    if any(m in text for m in _SUPPORTING_MARKERS):
        return "SUPPORTING"
    if any(m in text for m in _INSPECTION_MARKERS):
        return "REQUIRES_INSPECTION"
    if any(m in text for m in _UNCERTAIN_MARKERS):
        return "UNCERTAIN"
    return "SUPPORTING" if text else "UNCERTAIN"


def validate_action_plan_dependencies(
    actions: list[dict[str, Any]],
) -> tuple[list[dict[str, Any]], list[str]]:
    """Validate action dependency items for unknown prerequisites and circular graphs."""
    valid_ids = {str(a.get("action_id") or "").strip() for a in actions if a.get("action_id")}
    errors: list[str] = []
    edges: list[tuple[str, str]] = []
    normalized: list[dict[str, Any]] = []
    for a in actions:
        aid = str(a.get("action_id") or "").strip()
        if not aid:
            errors.append("Action item missing action_id.")
            continue
        prereqs = [
            str(p).strip() for p in (a.get("prerequisite_action_ids") or ()) if str(p).strip()
        ]
        unknown = [p for p in prereqs if p not in valid_ids]
        if unknown:
            errors.append(f"Action '{aid}' references unknown prerequisite(s): {unknown}.")
        for p in prereqs:
            if p in valid_ids:
                edges.append((aid, p))
        normalized.append(
            {
                "action_id": aid,
                "department_code": str(a.get("department_code") or ""),
                "description": sanitize_safe_summary(str(a.get("description") or ""), max_len=240),
                "prerequisite_action_ids": prereqs,
                "execution_mode": "sequential" if prereqs else "independent",
                "requires_approval": bool(a.get("requires_approval", True)),
                "readiness": "blocked_by_prerequisite" if prereqs else "ready",
            }
        )
    if edges and detect_circular_dependencies(edges):
        errors.append("Circular dependency detected in action plan.")
    return normalized, errors


def detect_circular_dependencies(dependencies: list[tuple[str, str]]) -> bool:
    """Return True if directed (task, depends_on) pairs contain a cycle."""
    graph: dict[str, list[str]] = {}
    for src, dst in dependencies:
        graph.setdefault(src, []).append(dst)
    visiting: set[str] = set()
    visited: set[str] = set()

    def _dfs(node: str) -> bool:
        if node in visiting:
            return True
        if node in visited:
            return False
        visiting.add(node)
        for nxt in graph.get(node, ()):
            if _dfs(nxt):
                return True
        visiting.discard(node)
        visited.add(node)
        return False

    return any(_dfs(n) for n in list(graph))


def stable_delegation_idempotency_key(
    *,
    grievance_id: UUID,
    target_department_code: str,
    brief: str,
    case_version: int = 1,
    workflow_run_id: UUID | None = None,
) -> str:
    """Stable cross-run delegation key bound to case version & scoped objective."""
    dept_norm = target_department_code.strip().upper()
    brief_norm = " ".join((brief or "").lower().split())
    wf_part = str(workflow_run_id) if workflow_run_id else "wf"
    raw = f"{grievance_id}:v{int(case_version)}:{wf_part}:{dept_norm}:{brief_norm}"
    digest = hashlib.sha256(raw.encode()).hexdigest()[:16]
    return f"del:{grievance_id}:v{int(case_version)}:{dept_norm}:{digest}"


def build_supervisor_consolidation(
    *,
    primary_department_id: UUID,
    children: list[AiTaskAssignmentRecord],
    approvals_count: int,
    supervisor_summary: str,
    is_sensitive: bool = False,
    identity_hiding: bool = False,
    dependencies: list[tuple[str, str]] | None = None,
) -> dict[str, Any]:
    """Consolidate child agent findings with negation-safe, multilingual conflict detection."""
    completed: list[dict[str, Any]] = []
    incomplete: list[dict[str, Any]] = []
    responsibility_assessments: dict[str, ResponsibilityAssessment] = {}
    conflicts: list[str] = []
    primary_code: str | None = None
    supporting_codes: list[str] = []
    restricted = bool(is_sensitive or identity_hiding)

    for child in children:
        dept_code = child.target_department_code or str(child.target_department_id)
        if child.target_department_id == primary_department_id and primary_code is None:
            primary_code = dept_code
        elif dept_code not in supporting_codes:
            supporting_codes.append(dept_code)

        safe_text = sanitize_safe_summary(
            child.result_summary or child.outcome_detail or "", max_len=260
        )
        assessment = parse_department_responsibility(safe_text)
        responsibility_assessments[dept_code] = assessment
        entry = {
            "assignment_id": str(child.id),
            "department_code": dept_code,
            "status": child.status,
            "outcome": child.outcome,
            "responsibility": assessment,
            "summary": safe_text,
        }
        if child.status == "completed":
            completed.append(entry)
            cleaned_no_neg = _NEGATED_CONFLICT_RE.sub("", safe_text)
            low_clean = cleaned_no_neg.lower()
            if assessment == "NOT_RESPONSIBLE":
                conflicts.append(f"{dept_code} declined primary responsibility ({assessment}).")
            elif "disagree" in low_clean or re.search(r"\bconflict\b", low_clean):
                conflicts.append(
                    f"{dept_code} reported an explicit disagreement: {safe_text[:120]}"
                )
        else:
            incomplete.append(entry)

    primary_claimants = [
        c["department_code"] for c in completed if c["responsibility"] == "PRIMARY"
    ]
    if len(primary_claimants) >= 2:
        conflicts.append(
            f"Multiple incompatible PRIMARY responsibility claims: {', '.join(primary_claimants)}."
        )

    if completed and all(c["responsibility"] == "NOT_RESPONSIBLE" for c in completed):
        conflicts.append("All investigated departments declined responsibility.")

    dep_list = list(dependencies or ())
    if dep_list and detect_circular_dependencies(dep_list):
        conflicts.append("Circular dependency detected in recommended department action plan.")

    if primary_code is None and completed:
        primary_code = (
            primary_claimants[0] if primary_claimants else completed[0]["department_code"]
        )
    supporting_codes = [c for c in supporting_codes if c != primary_code]

    unique_conflicts = list(dict.fromkeys(conflicts))
    requires_human_review = bool(
        restricted or unique_conflicts or incomplete or approvals_count > 0
    )

    if approvals_count > 0:
        coordination_outcome: CoordinationOutcome = "waiting_for_approval"
    elif restricted or unique_conflicts:
        coordination_outcome = "human_review_required"
    elif incomplete and completed:
        coordination_outcome = "partially_complete"
    elif incomplete and not completed:
        has_provider_err = any(i["outcome"] == "provider_error" for i in incomplete)
        coordination_outcome = "provider_error" if has_provider_err else "failed"
    else:
        coordination_outcome = "complete"

    if restricted:
        citizen_safe_summary = "Your request is under restricted review by an authorized officer."
    elif coordination_outcome == "partially_complete":
        citizen_safe_summary = (
            "Part of the inter-department review is complete; remaining checks are pending."
        )
    elif coordination_outcome == "waiting_for_approval":
        citizen_safe_summary = (
            "Department review completed; recommended action is awaiting supervisor approval."
        )
    elif coordination_outcome == "human_review_required":
        citizen_safe_summary = (
            "Department findings require human supervisor review to confirm ownership."
        )
    elif coordination_outcome in {"failed", "provider_error"}:
        citizen_safe_summary = (
            "Review could not be completed automatically and is queued for staff."
        )
    elif completed:
        citizen_safe_summary = (
            "Relevant department review(s) completed and briefing prepared for officer action."
        )
    else:
        citizen_safe_summary = "Coordination initiated; awaiting department review."

    return {
        "primary_department_code": primary_code,
        "supporting_department_codes": supporting_codes,
        "completed_departments": [c["department_code"] for c in completed],
        "incomplete_departments": [
            {
                "department_code": i["department_code"],
                "status": i["status"],
                "outcome": i["outcome"],
            }
            for i in incomplete
        ],
        "responsibility_assessments": responsibility_assessments,
        "conflicts": unique_conflicts,
        "action_dependencies": [{"task": a, "depends_on": b} for a, b in dep_list],
        "pending_approvals_count": approvals_count,
        "requires_human_review": requires_human_review,
        "coordination_outcome": coordination_outcome,
        "coordination_mode": (
            "multi_department"
            if len(children) >= 2
            else ("single_department" if len(children) == 1 else "supervisor_only")
        ),
        "consolidation_summary": sanitize_safe_summary(supervisor_summary, max_len=500),
        "citizen_safe_progress_summary": citizen_safe_summary,
        "visibility": "staff_restricted",
    }


def _supervisor_tools() -> list[ToolSchemaSpec]:
    return [
        ToolSchemaSpec(
            name="supervisor.inspect_work",
            description=(
                "Inspect authorized work items, existing task assignments, and pending approvals "
                "for the current grievance."
            ),
            parameters_schema={"type": "object", "properties": {}, "additionalProperties": False},
        ),
        ToolSchemaSpec(
            name="supervisor.request_update",
            description="Check current status and result summary of a child assignment by UUID.",
            parameters_schema={
                "type": "object",
                "properties": {"assignment_id": {"type": "string"}},
                "required": ["assignment_id"],
                "additionalProperties": False,
            },
        ),
        PHASE4_TOOL_SCHEMAS["supervisor.delegate"],
    ]


class SupervisorCoordinationService:
    """Bounded Supervisor AI coordinator managing multi-department delegation trees safely."""

    def __init__(
        self,
        phase4_repo: Phase4Repository,
        catalogue_repo: ClassificationRepository,
        work_executor: DepartmentWorkExecutionService,
        transport: DepartmentModelTransport,
        settings: Settings | None = None,
    ) -> None:
        self._repo = phase4_repo
        self._catalogue_repo = catalogue_repo
        self._work_executor = work_executor
        self._transport = transport
        self._settings = settings or get_settings()

    def get_overview(
        self, actor: AuthenticatedCitizen, *, grievance_ref_or_id: str | None = None
    ) -> StaffSupervisorOverviewResponse:
        return self._repo.get_staff_overview(actor.user_id, grievance_ref_or_id=grievance_ref_or_id)

    def list_assignments(
        self,
        actor: AuthenticatedCitizen,
        *,
        root_id: UUID | None = None,
        grievance_ref_or_id: str | None = None,
    ) -> list[AiTaskAssignmentRecord]:
        return self._repo.list_assignments_for_actor(
            actor.user_id,
            root_id=root_id,
            grievance_ref_or_id=grievance_ref_or_id,
        )

    def coordinate_task(
        self,
        actor: AuthenticatedCitizen,
        payload: SupervisorCoordinateRequest,
        *,
        is_system_orchestrator: bool = False,
    ) -> SupervisorCoordinateResponse:
        idem_key = (
            payload.idempotency_key.strip()
            if payload.idempotency_key
            else f"sup:{actor.user_id}:{payload.grievance_ref_or_id}:{uuid.uuid4().hex[:12]}"
        )
        root_kwargs: dict[str, Any] = {
            "grievance_ref_or_id": payload.grievance_ref_or_id,
            "brief": payload.objective,
            "idempotency_key": idem_key,
            "max_depth": payload.max_depth,
            "max_children": payload.max_children,
            "timeout_seconds": payload.timeout_seconds,
        }
        if is_system_orchestrator:
            root_kwargs["is_system_orchestrator"] = True
        root = self._repo.create_supervisor_root_assignment(actor.user_id, **root_kwargs)
        assert root.grievance_id is not None

        if is_system_orchestrator and callable(
            getattr(self._catalogue_repo, "load_catalogue_for_system", None)
        ):
            catalogue = self._catalogue_repo.load_catalogue_for_system()
        else:
            catalogue = self._catalogue_repo.load_catalogue(actor.user_id)
        provider, model = resolve_classifier_provider_and_model(self._settings)

        # D1-21 / A05: Authoritative sensitivity lookup — validate strict bools & FAIL CLOSED
        # before sending ANY case context to the supervisor model or initiating delegation.
        sensitivity_lookup_failed = False
        is_sensitive = True
        identity_hiding = True
        flags_fn = getattr(self._repo, "get_grievance_sensitivity_flags", None)
        if callable(flags_fn):
            try:
                raw_flags = (
                    flags_fn(actor.user_id, root.grievance_id, is_system_orchestrator=True)
                    if is_system_orchestrator
                    else flags_fn(actor.user_id, root.grievance_id)
                )
                if (
                    not isinstance(raw_flags, tuple)
                    or len(raw_flags) != 2
                    or not isinstance(raw_flags[0], bool)
                    or not isinstance(raw_flags[1], bool)
                ):
                    raise ValueError("Sensitivity flags must be a strict (bool, bool) tuple.")
                is_sensitive, identity_hiding = raw_flags
            except Exception:
                sensitivity_lookup_failed = True
        else:
            scope = root.allowed_scope or {}
            if (
                "is_sensitive" in scope
                and "identity_hiding" in scope
                and isinstance(scope["is_sensitive"], bool)
                and isinstance(scope["identity_hiding"], bool)
            ):
                is_sensitive = scope["is_sensitive"]
                identity_hiding = scope["identity_hiding"]
            else:
                sensitivity_lookup_failed = True

        if sensitivity_lookup_failed:
            blocked_consolidation = build_supervisor_consolidation(
                primary_department_id=root.target_department_id,
                children=[],
                approvals_count=0,
                supervisor_summary=(
                    "Coordination blocked: authoritative sensitivity lookup unavailable."
                ),
                is_sensitive=True,
                identity_hiding=True,
            )
            blocked_consolidation["errors"] = ["AUTHORITATIVE_SENSITIVITY_LOOKUP_FAILED"]
            root = self._repo.update_assignment_state(
                actor.user_id,
                root.id,
                status="blocked",
                outcome="denied",
                outcome_detail="AUTHORITATIVE_SENSITIVITY_LOOKUP_FAILED",
                result_summary=(
                    "Supervisor coordination blocked before model invocation because "
                    "authoritative sensitivity/identity-hiding flags could not be verified."
                ),
            )
            return SupervisorCoordinateResponse(
                root_assignment=root,
                child_assignments=[],
                created_approvals=[],
                execution_events=self._repo.list_execution_events(
                    actor.user_id, grievance_id=root.grievance_id
                ),
                consolidation=blocked_consolidation,
            )

        # A04: Authoritative case version for stable cross-run delegation identity.
        case_version = int((root.allowed_scope or {}).get("case_version") or 1)
        ver_fn = getattr(self._repo, "get_grievance_version", None)
        if callable(ver_fn):
            try:
                loaded_v = ver_fn(actor.user_id, root.grievance_id)
                if isinstance(loaded_v, int) and loaded_v >= 1:
                    case_version = loaded_v
            except Exception:
                pass

        dept_summary = [
            {
                "source_department_id": d.source_department_id,
                "department_name": d.department_name,
                "service_scope": d.service_scope,
            }
            for d in catalogue.departments
        ]
        sys_prompt = (
            "You are LokSuno's Supervisor AI Coordinator. Coordinate investigation across "
            "authorized departments via inspect_work, request_update, and delegate tools.\n"
            "Rules:\n"
            "1. Decide conditionally whether multi-department delegation adds value. For simple "
            "single-department grievances, delegate only to that one department (do NOT force "
            "unnecessary multi-agent calls).\n"
            "2. Use ONLY departments present in the provided catalogue; never invent department "
            "codes or delegate duplicate tasks to the same department.\n"
            "3. Give each delegated department a concise, scoped investigation brief.\n"
            "4. Never fabricate outcomes or agreement — when departments disagree or one is "
            "unavailable, explicitly surface the conflict or incomplete investigation.\n"
            "5. Never attempt to close sensitive grievances or reject grievances. Preserve "
            "sensitive/identity-hiding isolation."
        )
        user_ctx = {
            "grievance_ref": root.tracking_ref or str(root.grievance_id),
            "origin_department_id": str(root.target_department_id),
            "objective": payload.objective,
            "requested_target_department_code": payload.target_department_code,
            "is_sensitive": is_sensitive,
            "identity_hiding": identity_hiding,
            "departments": dept_summary,
            "limits": {
                "max_depth": payload.max_depth,
                "max_children": payload.max_children,
            },
        }
        messages: list[ModelTurnMessage] = [
            ModelTurnMessage(role="system", content=sys_prompt),
            ModelTurnMessage(role="user", content=json.dumps(user_ctx)),
        ]
        tools = _supervisor_tools()

        children: list[AiTaskAssignmentRecord] = []
        created_approvals: list[AiActionApprovalRecord] = []
        seen_delegations: dict[tuple[str, str], AiTaskAssignmentRecord] = {}
        tool_calls_used = 0
        final_summary = ""
        root_status = "completed"
        root_outcome = "done"

        for _step in range(1, MAX_SUPERVISOR_STEPS + 1):
            try:
                turn = self._transport.complete_turn(
                    provider=provider,
                    model=model,
                    temperature=0.0,
                    messages=messages,
                    tools=tools,
                    timeout_seconds=float(payload.timeout_seconds),
                    max_tokens=1024,
                )
            except ModelRuntimeError as exc:
                root = self._repo.update_assignment_state(
                    actor.user_id,
                    root.id,
                    status="failed",
                    outcome="provider_error",
                    outcome_detail=exc.detail[:400],
                    result_summary=f"Supervisor model unavailable ({exc.code}): {exc.detail}",
                )
                return SupervisorCoordinateResponse(
                    root_assignment=root,
                    child_assignments=children,
                    created_approvals=created_approvals,
                    execution_events=self._repo.list_execution_events(
                        actor.user_id, grievance_id=root.grievance_id
                    ),
                )

            messages.append(
                ModelTurnMessage(
                    role="assistant",
                    content=turn.text or "",
                    tool_calls=list(turn.tool_calls),
                )
            )
            if not turn.tool_calls:
                final_summary = redact_secrets((turn.text or "").strip())
                break

            for tc in turn.tool_calls:
                if tool_calls_used >= MAX_SUPERVISOR_TOOLS:
                    root_status = "failed"
                    root_outcome = "budget_exhausted"
                    final_summary = "Supervisor tool budget reached before completion."
                    break
                tool_calls_used += 1

                if tc.tool_name == "supervisor.inspect_work":
                    ov = self._repo.get_staff_overview(
                        actor.user_id,
                        grievance_ref_or_id=root.tracking_ref or str(root.grievance_id),
                    )
                    res_obj = {
                        "work_items": [
                            {
                                "id": str(w.work_item.id),
                                "department": w.department_code,
                                "status": w.work_item.status,
                                "result_summary": w.result_summary,
                            }
                            for w in ov.work_items
                        ],
                        "pending_approvals": len(
                            [a for a in ov.approvals if a.status == "PENDING"]
                        ),
                    }
                    messages.append(
                        ModelTurnMessage(
                            role="tool",
                            content=json.dumps(res_obj),
                            tool_call_id=tc.call_id,
                            tool_name=tc.tool_name,
                        )
                    )
                    continue

                if tc.tool_name == "supervisor.request_update":
                    aid_str = str((tc.arguments or {}).get("assignment_id", ""))
                    found = next((c for c in children if str(c.id) == aid_str), None)
                    upd = (
                        {
                            "status": found.status,
                            "outcome": found.outcome,
                            "summary": found.result_summary,
                        }
                        if found
                        else {"error": "Assignment not found in current tree."}
                    )
                    messages.append(
                        ModelTurnMessage(
                            role="tool",
                            content=json.dumps(upd),
                            tool_call_id=tc.call_id,
                            tool_name=tc.tool_name,
                        )
                    )
                    continue

                if tc.tool_name == "supervisor.delegate":
                    try:
                        d_args = DelegateTaskArgs.model_validate(tc.arguments)
                    except Exception as exc:
                        messages.append(
                            ModelTurnMessage(
                                role="tool",
                                content=json.dumps({"allowed": False, "error": str(exc)}),
                                tool_call_id=tc.call_id,
                                tool_name=tc.tool_name,
                            )
                        )
                        continue

                    dedup_key = (
                        d_args.target_department_code.strip().upper(),
                        " ".join(d_args.brief.lower().split()),
                    )
                    if dedup_key in seen_delegations:
                        prior_child = seen_delegations[dedup_key]
                        messages.append(
                            ModelTurnMessage(
                                role="tool",
                                content=json.dumps(
                                    {
                                        "assignment_id": str(prior_child.id),
                                        "target_department_code": (
                                            prior_child.target_department_code
                                        ),
                                        "status": prior_child.status,
                                        "outcome": prior_child.outcome,
                                        "deduplicated": True,
                                        "result_summary": prior_child.result_summary,
                                    },
                                    default=str,
                                ),
                                tool_call_id=tc.call_id,
                                tool_name=tc.tool_name,
                            )
                        )
                        continue

                    stable_key = stable_delegation_idempotency_key(
                        grievance_id=root.grievance_id,
                        target_department_code=d_args.target_department_code,
                        brief=d_args.brief,
                        case_version=case_version,
                        workflow_run_id=root.workflow_run_id,
                    )
                    child = self._execute_delegated_child(
                        actor=actor,
                        parent=root,
                        target_department_code=d_args.target_department_code,
                        brief=d_args.brief,
                        mode=d_args.mode,
                        idem_key=stable_key,
                        is_system_orchestrator=is_system_orchestrator,
                    )
                    seen_delegations[dedup_key] = child
                    children.append(child)
                    if child.status == "waiting_approval":
                        root_status = "waiting_approval"
                        root_outcome = "needs_approval"
                        created_approvals.extend(
                            self._repo.list_approvals(
                                actor.user_id,
                                status_filter="PENDING",
                                grievance_ref_or_id=str(root.grievance_id),
                                **(
                                    {"is_system_orchestrator": True}
                                    if is_system_orchestrator
                                    else {}
                                ),
                            )
                        )
                    elif child.status in {"blocked", "failed"} and child.outcome == "denied":
                        root_outcome = "denied"

                    child_payload = {
                        "assignment_id": str(child.id),
                        "target_department_code": child.target_department_code,
                        "status": child.status,
                        "outcome": child.outcome,
                        "outcome_detail": child.outcome_detail,
                        "result_summary": child.result_summary,
                        "pinned_revision_number": child.pinned_revision_number,
                    }
                    messages.append(
                        ModelTurnMessage(
                            role="tool",
                            content=json.dumps(child_payload, default=str),
                            tool_call_id=tc.call_id,
                            tool_name=tc.tool_name,
                        )
                    )
                    continue

                messages.append(
                    ModelTurnMessage(
                        role="tool",
                        content=json.dumps(
                            {"allowed": False, "error": "Unsupported supervisor tool."}
                        ),
                        tool_call_id=tc.call_id,
                        tool_name=tc.tool_name,
                    )
                )

            if root_outcome == "budget_exhausted":
                break

        # A03: Build and validate runtime action dependency plan across child findings.
        raw_actions: list[dict[str, Any]] = []
        prior_primary_action_id: str | None = None
        for idx, c in enumerate(children, start=1):
            d_code = c.target_department_code or str(c.target_department_id)
            action_id = f"action_{idx}_{d_code.lower()}"
            is_primary = c.target_department_id == root.target_department_id
            prereqs: list[str] = []
            if not is_primary and prior_primary_action_id is not None:
                prereqs.append(prior_primary_action_id)
            if is_primary and prior_primary_action_id is None:
                prior_primary_action_id = action_id
            raw_actions.append(
                {
                    "action_id": action_id,
                    "department_code": d_code,
                    "description": (c.result_summary or c.outcome_detail or f"Review by {d_code}")[
                        :200
                    ],
                    "prerequisite_action_ids": prereqs,
                    "requires_approval": True,
                }
            )
        validated_actions, dep_errors = validate_action_plan_dependencies(raw_actions)
        dep_edges = [
            (a["action_id"], p)
            for a in validated_actions
            for p in a.get("prerequisite_action_ids", ())
        ]

        consolidation = build_supervisor_consolidation(
            primary_department_id=root.target_department_id,
            children=children,
            approvals_count=len(created_approvals),
            supervisor_summary=final_summary,
            is_sensitive=is_sensitive,
            identity_hiding=identity_hiding,
            dependencies=dep_edges,
        )
        consolidation["action_dependency_plan"] = validated_actions
        consolidation["action_dependency_errors"] = dep_errors
        if dep_errors:
            consolidation["conflicts"] = list(
                dict.fromkeys([*consolidation["conflicts"], *dep_errors])
            )
            consolidation["requires_human_review"] = True
            consolidation["coordination_outcome"] = "human_review_required"
        # D1-16: Never fabricate waiting_approval when no approval record exists.
        if consolidation["coordination_outcome"] == "waiting_for_approval":
            root_status = "waiting_approval"
            root_outcome = "needs_approval"
        elif consolidation["coordination_outcome"] == "human_review_required":
            root_status = "blocked"
            root_outcome = "needs_approval"
        elif consolidation["coordination_outcome"] == "partially_complete":
            root_status = "blocked"
            root_outcome = "employee_unavailable"
        elif consolidation["coordination_outcome"] in {"failed", "provider_error"}:
            root_status = "failed"
            root_outcome = "provider_error"
        if not final_summary:
            if children:
                final_summary = "; ".join(
                    f"{c.target_department_code or 'dept'}: {c.status} "
                    f"({c.result_summary or c.outcome_detail or c.outcome})"
                    for c in children
                )
            else:
                final_summary = "Supervisor coordination finished."
        if consolidation["conflicts"]:
            conflict_note = " | CONFLICTS: " + "; ".join(consolidation["conflicts"])
            final_summary = (final_summary + conflict_note)[:1000]
        if consolidation["incomplete_departments"]:
            inc_codes = ", ".join(
                f"{x['department_code']} ({x['status']})"
                for x in consolidation["incomplete_departments"]
            )
            final_summary = (f"{final_summary} | INCOMPLETE: {inc_codes}")[:1000]

        sys_kw: dict[str, Any] = {"is_system_orchestrator": True} if is_system_orchestrator else {}
        root = self._repo.update_assignment_state(
            actor.user_id,
            root.id,
            status=root_status,
            outcome=root_outcome,
            result_summary=final_summary,
            **sys_kw,
        )
        return SupervisorCoordinateResponse(
            root_assignment=root,
            child_assignments=children,
            created_approvals=created_approvals,
            execution_events=self._repo.list_execution_events(
                actor.user_id, grievance_id=root.grievance_id, **sys_kw
            ),
            consolidation=consolidation,
        )

    def _execute_delegated_child(
        self,
        *,
        actor: AuthenticatedCitizen,
        parent: AiTaskAssignmentRecord,
        target_department_code: str,
        brief: str,
        mode: str,
        idem_key: str,
        is_system_orchestrator: bool = False,
    ) -> AiTaskAssignmentRecord:
        assert parent.grievance_id is not None
        sys_kw: dict[str, Any] = {"is_system_orchestrator": True} if is_system_orchestrator else {}
        child = self._repo.delegate_child_assignment(
            actor.user_id,
            parent_assignment_id=parent.id,
            grievance_id=parent.grievance_id,
            target_department_code=target_department_code,
            brief=brief,
            mode="consult" if mode == "consult" else "work",
            idempotency_key=idem_key,
            **sys_kw,
        )

        # Create/load target dept work item and execute under its pinned employee
        target_wi = self._repo.ensure_delegated_work_item(actor.user_id, child.id, **sys_kw)
        exec_kw: dict[str, Any] = {
            "idempotency_key": f"exec-child:{child.id}",
            "objective_override": brief,
            "assignment_id": child.id,
        }
        if is_system_orchestrator:
            exec_kw["is_system_worker"] = True
        executed = self._work_executor.execute_work_item(actor, target_wi.work_item.id, **exec_kw)
        status_map = {
            "COMPLETED": ("completed", "done"),
            "WAITING_FOR_REVIEW": ("waiting_approval", "needs_approval"),
            "BLOCKED_EMPLOYEE_UNAVAILABLE": ("blocked", "employee_unavailable"),
            "FAILED": ("failed", "provider_error"),
        }
        c_status, c_outcome = status_map.get(
            executed.work_item.status, ("failed", "provider_error")
        )
        return self._repo.update_assignment_state(
            actor.user_id,
            child.id,
            status=c_status,
            outcome=c_outcome,
            outcome_detail=executed.work_item.blocked_reason or executed.error_detail,
            result_summary=executed.result_summary or executed.work_item.safe_summary,
            employee_run_id=executed.employee_run_id,
            work_item_id=executed.work_item.id,
            **sys_kw,
        )


def build_supervisor_coordination_service(
    settings: Settings | None = None,
) -> SupervisorCoordinationService:
    cfg = settings or get_settings()
    return SupervisorCoordinationService(
        phase4_repo=PostgresPhase4Repository(cfg),
        catalogue_repo=PostgresClassificationRepository(cfg),
        work_executor=build_work_execution_service(cfg),
        transport=HttpxDepartmentModelTransport(cfg),
        settings=cfg,
    )
