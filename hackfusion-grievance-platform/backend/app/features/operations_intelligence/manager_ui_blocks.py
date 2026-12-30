"""Validated, server-derived typed UI response blocks for the conversational Manager Agent.

Safety invariants:
- ZERO arbitrary HTML, JavaScript, markdown-script injection, or model-invented metrics.
- Every block is constructed deterministically on the server from actual validated tool
  outputs and validated against a strict Pydantic discriminated union (`extra="forbid"`).
- `config_diff_card` exposes precise field-by-field diffs (including line-level unified diffs
  for multiline `instructions`), current published revision, proposed version + SHA-256 hash,
  validation errors/warnings, and counts of preserved unrelated fields.
- Empty chart queries explicitly return `series=[]` and an honest `empty_reason` (never
  placeholder bars).
"""

from __future__ import annotations

import difflib
import json
from typing import Annotated, Any, Literal

from pydantic import BaseModel, ConfigDict, Field, TypeAdapter

from app.core.langfuse_tracing import redact_text

MAX_DIFF_LINES = 80
MAX_STR_LEN = 2400
MAX_TABLE_ROWS = 40


class DiffLine(BaseModel):
    model_config = ConfigDict(extra="forbid")

    kind: Literal["context", "added", "removed", "header"]
    text: str = Field(max_length=400)


class ConfigFieldChange(BaseModel):
    model_config = ConfigDict(extra="forbid")

    field: str = Field(max_length=80)
    current: str = Field(max_length=MAX_STR_LEN)
    proposed: str = Field(max_length=MAX_STR_LEN)
    is_multiline: bool = False
    diff_lines: list[DiffLine] = Field(default_factory=list, max_length=MAX_DIFF_LINES)


class ConfigDiffCardBlock(BaseModel):
    model_config = ConfigDict(extra="forbid")

    type: Literal["config_diff_card"] = "config_diff_card"
    proposal_id: str
    department_id: str
    source_department_id: str
    department_name: str
    action: Literal["CREATE", "DIFF"]
    status: Literal["PENDING", "PUBLISHING", "APPROVED", "REJECTED", "FAILED"] = "PENDING"
    current_published_revision: int | None = None
    base_draft_version: int | None = None
    proposal_version: int = Field(ge=1)
    content_sha256: str
    validation_valid: bool = True
    validation_errors: list[str] = Field(default_factory=list, max_length=20)
    validation_warnings: list[str] = Field(default_factory=list, max_length=20)
    manual_edited: bool = False
    preserved_fields_count: int = 0
    live_employee_untouched: bool = True
    is_latest: bool = True
    historical_only: bool = False
    superseded_by_version: int | None = None
    changes: list[ConfigFieldChange] = Field(default_factory=list, max_length=30)


class EmployeeTableRow(BaseModel):
    model_config = ConfigDict(extra="forbid")

    department_id: str
    source_department_id: str
    department_name: str
    live_status: str
    published_revision: int | None = None
    model: str | None = None
    taluka_scope_count: int = 0
    pending_proposal_id: str | None = None
    pending_proposal_version: int | None = None
    pending_proposal_action: str | None = None


class EmployeeTableBlock(BaseModel):
    model_config = ConfigDict(extra="forbid")

    type: Literal["employee_table"] = "employee_table"
    title: str
    policy_version: str | None = None
    total: int = 0
    rows: list[EmployeeTableRow] = Field(default_factory=list, max_length=MAX_TABLE_ROWS)


class GrievanceTableRow(BaseModel):
    model_config = ConfigDict(extra="forbid")

    reference: str
    category: str
    status: str
    severity: str | None = None
    summary: str = Field(max_length=240)
    error_code: str | None = None
    recommended_action: str | None = None


class GrievanceTableBlock(BaseModel):
    model_config = ConfigDict(extra="forbid")

    type: Literal["grievance_table"] = "grievance_table"
    title: str
    total: int = 0
    rows: list[GrievanceTableRow] = Field(default_factory=list, max_length=MAX_TABLE_ROWS)
    empty_reason: str | None = None


class KpiMetric(BaseModel):
    model_config = ConfigDict(extra="forbid")

    label: str = Field(max_length=60)
    value: str = Field(max_length=40)
    detail: str | None = Field(default=None, max_length=100)
    tone: Literal["neutral", "success", "warning", "danger"] = "neutral"


class KpiRowBlock(BaseModel):
    model_config = ConfigDict(extra="forbid")

    type: Literal["kpi_row"] = "kpi_row"
    title: str
    items: list[KpiMetric] = Field(default_factory=list, max_length=8)


class BarChartPoint(BaseModel):
    model_config = ConfigDict(extra="forbid")

    label: str = Field(max_length=60)
    value: float = Field(ge=0)


class BarChartBlock(BaseModel):
    model_config = ConfigDict(extra="forbid")

    type: Literal["bar_chart"] = "bar_chart"
    title: str
    subtitle: str | None = None
    unit: str = ""
    series: list[BarChartPoint] = Field(default_factory=list, max_length=20)
    empty_reason: str | None = None


class PolicyComparisonRow(BaseModel):
    model_config = ConfigDict(extra="forbid")

    attribute: str = Field(max_length=80)
    left_value: str = Field(max_length=500)
    right_value: str = Field(max_length=500)
    changed: bool = False


class PolicyComparisonBlock(BaseModel):
    model_config = ConfigDict(extra="forbid")

    type: Literal["policy_comparison"] = "policy_comparison"
    title: str
    left_label: str
    right_label: str
    rows: list[PolicyComparisonRow] = Field(default_factory=list, max_length=30)
    note: str | None = None
    historical_unverified: bool = False


class ErrorReportBlock(BaseModel):
    model_config = ConfigDict(extra="forbid")

    type: Literal["error_report"] = "error_report"
    error_code: str = Field(max_length=80)
    title: str = Field(max_length=120)
    detail: str = Field(max_length=600)
    source: str = Field(default="manager_agent", max_length=100)
    recoverable: bool = True
    suggested_action: str | None = Field(default=None, max_length=240)


class WorkforceTableRow(BaseModel):
    model_config = ConfigDict(extra="forbid")

    department_id: str
    source_department_id: str
    department_name: str
    employee_status: str
    published_revision: int | None = None
    workforce_state: Literal[
        "unconfigured",
        "unpublished",
        "paused",
        "failed",
        "active",
        "waiting",
        "stale_unknown",
        "idle",
    ]
    open_grievances: int = 0
    resolved_or_closed_grievances: int = 0
    completed_jobs: int = 0
    pending_jobs: int = 0
    failed_jobs: int = 0
    dead_letter_jobs: int = 0
    waiting_threads: int = 0
    pending_approvals: int = 0
    open_work_orders: int = 0
    error_codes: list[str] = Field(default_factory=list, max_length=10)
    completed_jobs_with_open_cases: bool = False


class WorkforceTableBlock(BaseModel):
    model_config = ConfigDict(extra="forbid")

    type: Literal["workforce_table"] = "workforce_table"
    title: str
    total: int = 0
    active_leases: int = 0
    heartbeat_status: Literal["fresh", "stale", "missing"] = "missing"
    latest_heartbeat_at: str | None = None
    rows: list[WorkforceTableRow] = Field(default_factory=list, max_length=28)
    note: str | None = None


class CaseWaitItem(BaseModel):
    model_config = ConfigDict(extra="forbid")

    wait_kind: str
    resume_event_kind: str | None = None
    status: str
    wake_at: str | None = None


class CaseToolStepItem(BaseModel):
    model_config = ConfigDict(extra="forbid")

    tool_name: str
    status: str
    duration_ms: int | None = None
    error_code: str | None = None
    created_at: str | None = None


class CaseTimelineBlock(BaseModel):
    model_config = ConfigDict(extra="forbid")

    type: Literal["case_timeline"] = "case_timeline"
    tracking_ref: str
    department_code: str
    case_status: str
    case_version: int = 1
    priority: str = "MEDIUM"
    thread_status: str | None = None
    epoch: int | None = None
    checkpoint_cursor: str | None = None
    active_leases: int = 0
    heartbeat_status: Literal["fresh", "stale", "missing"] = "missing"
    blocker_code: str
    blocker_detail: str
    next_permitted_action: str
    waits: list[CaseWaitItem] = Field(default_factory=list, max_length=10)
    tool_steps: list[CaseToolStepItem] = Field(default_factory=list, max_length=20)
    source_refs: list[str] = Field(default_factory=list, max_length=10)


class RecoveryProposalCardBlock(BaseModel):
    model_config = ConfigDict(extra="forbid")

    type: Literal["recovery_proposal_card"] = "recovery_proposal_card"
    proposal_id: str
    operation: str
    status: Literal[
        "PENDING", "CLAIMING", "BLOCKED", "APPROVED", "REJECTED", "FAILED", "UNKNOWN"
    ] = "PENDING"
    content_sha256: str
    permissible: bool = True
    blocked_reason: str | None = None
    target_label: str
    case_version: int | None = None
    impact_summary: str
    reason: str
    approval_endpoint: str
    executed: bool = False
    worker_started: bool = False


class ToolSourcesBlock(BaseModel):
    model_config = ConfigDict(extra="forbid")

    type: Literal["tool_sources"] = "tool_sources"
    tool_name: str
    outcome: Literal["SUCCEEDED", "FAILED", "BLOCKED", "DENIED"]
    duration_ms: int = 0
    source_refs: list[str] = Field(default_factory=list, max_length=12)
    summary: str = Field(default="", max_length=240)


ManagerUiBlock = Annotated[
    ConfigDiffCardBlock
    | EmployeeTableBlock
    | GrievanceTableBlock
    | KpiRowBlock
    | BarChartBlock
    | PolicyComparisonBlock
    | ErrorReportBlock
    | WorkforceTableBlock
    | CaseTimelineBlock
    | RecoveryProposalCardBlock
    | ToolSourcesBlock,
    Field(discriminator="type"),
]

_UI_BLOCK_ADAPTER = TypeAdapter(ManagerUiBlock)


def validate_ui_blocks(raw_blocks: list[dict[str, Any]]) -> list[dict[str, Any]]:
    """Validate and serialize UI blocks strictly; drops any malformed/unknown block."""
    valid: list[dict[str, Any]] = []
    for raw in raw_blocks:
        try:
            parsed = _UI_BLOCK_ADAPTER.validate_python(raw)
            valid.append(parsed.model_dump(mode="json"))
        except Exception:
            continue
    return valid


def _stringify(val: Any) -> str:
    if val is None:
        return "not set"
    if isinstance(val, bool):
        return "true" if val else "false"
    if isinstance(val, (list, tuple)):
        return redact_text(", ".join(str(x) for x in val) or "none", max_len=MAX_STR_LEN)
    if isinstance(val, dict):
        return redact_text(json.dumps(val, sort_keys=True), max_len=MAX_STR_LEN)
    return redact_text(str(val), max_len=MAX_STR_LEN)


def _compute_unified_diff_lines(before: str, after: str) -> list[DiffLine]:
    raw_lines = list(
        difflib.unified_diff(
            (before or "").splitlines(),
            (after or "").splitlines(),
            fromfile="current",
            tofile="proposed",
            n=2,
            lineterm="",
        )
    )
    out: list[DiffLine] = []
    for ln in raw_lines:
        if ln.startswith("---") or ln.startswith("+++"):
            continue
        if ln.startswith("@@"):
            kind: Literal["context", "added", "removed", "header"] = "header"
        elif ln.startswith("+"):
            kind = "added"
        elif ln.startswith("-"):
            kind = "removed"
        else:
            kind = "context"
        out.append(DiffLine(kind=kind, text=redact_text(ln, max_len=380)))
        if len(out) >= MAX_DIFF_LINES:
            break
    return out


def compute_config_field_changes(
    *,
    current_snapshot: dict[str, Any] | None,
    proposed_draft: dict[str, Any],
) -> tuple[list[ConfigFieldChange], int]:
    """Compare live employee snapshot vs proposed draft field-by-field.

    Returns `(changed_fields, preserved_unrelated_fields_count)`.
    """
    cur = current_snapshot or {}
    changes: list[ConfigFieldChange] = []
    preserved = 0

    def check(field_name: str, before: Any, after: Any, *, multiline: bool = False) -> None:
        nonlocal preserved
        if multiline:
            raw_before = str(before or "")
            raw_after = str(after or "")
            if raw_before == raw_after:
                preserved += 1
                return
            diff_lines = _compute_unified_diff_lines(raw_before, raw_after)
            changes.append(
                ConfigFieldChange(
                    field=field_name,
                    current=redact_text(raw_before, max_len=MAX_STR_LEN),
                    proposed=redact_text(raw_after, max_len=MAX_STR_LEN),
                    is_multiline=True,
                    diff_lines=diff_lines,
                )
            )
            return
        b_str = _stringify(before)
        a_str = _stringify(after)
        if before == after or b_str == a_str:
            preserved += 1
            return
        changes.append(
            ConfigFieldChange(
                field=field_name,
                current=b_str,
                proposed=a_str,
                is_multiline=False,
            )
        )

    check("employee_name", cur.get("employee_name"), proposed_draft.get("employee_name"))
    check("model_provider", cur.get("model_provider"), proposed_draft.get("model_provider"))
    check("model_name", cur.get("model_name"), proposed_draft.get("model_name"))
    check("temperature", cur.get("temperature"), proposed_draft.get("temperature"))
    check("purpose", cur.get("purpose"), proposed_draft.get("purpose"))
    check(
        "instructions",
        cur.get("instructions"),
        proposed_draft.get("instructions"),
        multiline=True,
    )

    cur_limits = dict(cur.get("operational_limits") or {})
    prop_limits = dict(proposed_draft.get("operational_limits") or {})
    for lk in (
        "timeout_seconds",
        "max_steps_per_run",
        "max_tool_calls_per_run",
        "max_daily_runs",
        "max_tokens_per_run",
    ):
        if lk in prop_limits or lk in cur_limits:
            check(f"operational_limits.{lk}", cur_limits.get(lk), prop_limits.get(lk))

    cur_tools = sorted(
        str(t) for t in (cur.get("tool_names") or []) if t
    )
    prop_tools = sorted(
        str(g.get("tool_name"))
        for g in (proposed_draft.get("tool_grants") or [])
        if isinstance(g, dict) and g.get("tool_name")
    )
    check("tool_grants", cur_tools, prop_tools)

    cur_caps = sorted(str(c) for c in (cur.get("enabled_capabilities") or []))
    prop_caps = sorted(str(c) for c in (proposed_draft.get("enabled_capabilities") or []))
    check("enabled_capabilities", cur_caps, prop_caps)

    check("scope_mode", cur.get("scope_mode"), proposed_draft.get("scope_mode"))
    cur_jurs = sorted(str(j) for j in (cur.get("jurisdiction_ids") or []))
    prop_jurs = sorted(str(j) for j in (proposed_draft.get("jurisdiction_ids") or []))
    if cur_jurs != prop_jurs:
        check(
            "jurisdiction_ids",
            f"{len(cur_jurs)} jurisdiction(s)",
            f"{len(prop_jurs)} jurisdiction(s)",
        )
    else:
        preserved += 1

    return changes, preserved


def build_config_diff_card(detail: dict[str, Any]) -> ConfigDiffCardBlock:
    """Build a validated `config_diff_card` from an enriched proposal detail dict."""
    val = detail.get("validation") or {}
    err_msgs = [
        redact_text(str(e.get("message") if isinstance(e, dict) else e), max_len=240)
        for e in (val.get("errors") or [])
    ]
    warn_msgs = [
        redact_text(str(w.get("message") if isinstance(w, dict) else w), max_len=240)
        for w in (val.get("warnings") or [])
    ]
    changes, preserved = compute_config_field_changes(
        current_snapshot=detail.get("current_employee_snapshot"),
        proposed_draft=dict(detail.get("draft") or {}),
    )
    raw_action = str(detail.get("action") or "DIFF")
    action: Literal["CREATE", "DIFF"] = "CREATE" if raw_action == "CREATE" else "DIFF"
    raw_status = str(detail.get("status") or "PENDING")
    status: Literal["PENDING", "PUBLISHING", "APPROVED", "REJECTED", "FAILED"] = (
        raw_status  # type: ignore[assignment]
        if raw_status in {"PENDING", "PUBLISHING", "APPROVED", "REJECTED", "FAILED"}
        else "PENDING"
    )
    return ConfigDiffCardBlock(
        proposal_id=str(detail["proposal_id"]),
        department_id=str(detail["department_id"]),
        source_department_id=str(detail.get("source_department_id") or ""),
        department_name=str(detail.get("department_name") or ""),
        action=action,
        status=status,
        current_published_revision=detail.get("previous_revision"),
        base_draft_version=detail.get("base_draft_version"),
        proposal_version=int(detail.get("proposal_version") or 1),
        content_sha256=str(detail.get("content_sha256") or ""),
        validation_valid=bool(val.get("valid", detail.get("validation_valid", True))),
        validation_errors=err_msgs,
        validation_warnings=warn_msgs,
        manual_edited=bool(detail.get("manual_edited")),
        preserved_fields_count=preserved,
        live_employee_untouched=(status != "APPROVED"),
        changes=changes,
    )


def build_ui_blocks_for_tool(
    *,
    tool_name: str,
    outcome: Literal["SUCCEEDED", "FAILED", "BLOCKED", "DENIED"],
    result_payload: dict[str, Any],
    duration_ms: int,
    source_refs: list[str],
    enriched_proposals: list[dict[str, Any]] | None = None,
) -> list[dict[str, Any]]:
    """Deterministically build validated UI blocks from ONE tool's real server output."""
    blocks: list[BaseModel] = []

    if outcome in {"FAILED", "BLOCKED", "DENIED"}:
        err_code = str(result_payload.get("error_code") or outcome)
        detail = _stringify(result_payload.get("detail") or result_payload.get("note") or err_code)
        blocks.append(
            ErrorReportBlock(
                error_code=err_code,
                title=f"Tool {tool_name} {outcome.lower()}",
                detail=detail[:600],
                source=tool_name,
                recoverable=(outcome != "DENIED"),
                suggested_action=(
                    "Check arguments, permissions, or refresh proposal state before retrying."
                ),
            )
        )
        return validate_ui_blocks([b.model_dump(mode="json") for b in blocks])

    if tool_name in {"employees.edit_proposal", "employees.compare_revisions", "employees.propose_onboarding"}:
        for prop_detail in (enriched_proposals or [])[:3]:
            blocks.append(build_config_diff_card(prop_detail))

    elif tool_name == "employees.list":
        rows = [
            EmployeeTableRow(
                department_id=str(d["department_id"]),
                source_department_id=str(d["source_department_id"]),
                department_name=str(d["department_name"]),
                live_status=str(d["live_status"]),
                published_revision=d.get("published_revision"),
                model=d.get("model"),
                taluka_scope_count=int(d.get("taluka_scope_count") or 0),
                pending_proposal_id=d.get("pending_proposal_id"),
                pending_proposal_version=d.get("pending_proposal_version"),
                pending_proposal_action=d.get("pending_proposal_action"),
            )
            for d in (result_payload.get("departments") or [])[:MAX_TABLE_ROWS]
        ]
        blocks.append(
            EmployeeTableBlock(
                title="Department AI employees",
                policy_version=result_payload.get("policy_version"),
                total=int(result_payload.get("total") or len(rows)),
                rows=rows,
            )
        )

    elif tool_name == "employees.request_recovery_review":
        g_rows = [
            GrievanceTableRow(
                reference=str(c.get("tracking_ref") or c.get("job_id")),
                category=str(result_payload.get("source_department_id") or ""),
                status=str(c.get("grievance_status") or c.get("job_status") or ""),
                severity="HIGH",
                summary=f"Job {str(c.get('job_id') or '')[:8]} blocked ({c.get('error_code') or 'unknown'})",
                error_code=c.get("error_code"),
                recommended_action="Publish employee, then approve recovery",
            )
            for c in (result_payload.get("cases") or [])[:MAX_TABLE_ROWS]
        ]
        blocks.append(
            GrievanceTableBlock(
                title=f"Blocked cases for {result_payload.get('source_department_id') or 'department'}",
                total=int(result_payload.get("blocked_cases_count") or len(g_rows)),
                rows=g_rows,
                empty_reason="No blocked cases found for this department." if not g_rows else None,
            )
        )

    elif tool_name == "operations.overview":
        dlq = int(result_payload.get("dead_letter_count") or 0)
        failed = int(result_payload.get("failed_count") or 0)
        findings_total = int(result_payload.get("active_findings_total") or 0)
        escalated = int(result_payload.get("escalated_incidents_count") or 0)
        blocks.append(
            KpiRowBlock(
                title="Live operations snapshot",
                items=[
                    KpiMetric(
                        label="Dead-letter jobs",
                        value=str(dlq),
                        tone="danger" if dlq > 0 else "success",
                    ),
                    KpiMetric(
                        label="Failed jobs",
                        value=str(failed),
                        tone="warning" if failed > 0 else "neutral",
                    ),
                    KpiMetric(
                        label="Active findings",
                        value=str(findings_total),
                        tone="warning" if findings_total > 0 else "success",
                    ),
                    KpiMetric(
                        label="Escalated incidents",
                        value=str(escalated),
                        tone="danger" if escalated > 0 else "neutral",
                    ),
                ],
            )
        )
        job_counts = dict(result_payload.get("job_status_counts") or {})
        series = [
            BarChartPoint(label=str(k), value=float(v))
            for k, v in sorted(job_counts.items())
            if isinstance(v, (int, float)) and v > 0
        ]
        blocks.append(
            BarChartBlock(
                title="Workflow jobs by status",
                subtitle=result_payload.get("department_filter") or "All departments",
                unit="jobs",
                series=series,
                empty_reason="No workflow jobs returned for this query." if not series else None,
            )
        )
        top_findings = list(result_payload.get("top_findings") or [])
        if top_findings:
            blocks.append(
                GrievanceTableBlock(
                    title="Top active findings",
                    total=findings_total,
                    rows=[
                        GrievanceTableRow(
                            reference=str(f.get("source_record_id") or "")[:12],
                            category=str(f.get("category") or ""),
                            status=str(f.get("severity") or ""),
                            severity=str(f.get("severity") or ""),
                            summary=str(f.get("title") or "")[:240],
                            recommended_action=f.get("recovery_operation"),
                        )
                        for f in top_findings[:15]
                    ],
                )
            )
        if result_payload.get("worker_liveness"):
            wl = dict(result_payload["worker_liveness"])
            hb = str(wl.get("heartbeat_status") or "missing")
            if hb != "fresh":
                blocks.append(
                    ErrorReportBlock(
                        error_code=f"WORKER_HEARTBEAT_{hb.upper()}",
                        title="Worker heartbeat not fresh",
                        detail=(
                            f"Active leases: {wl.get('active_leases', 0)} · "
                            f"latest heartbeat: {wl.get('latest_heartbeat_at') or 'missing'}. "
                            "Do not assume background jobs are executing."
                        ),
                        source="app.workflow_jobs",
                        recoverable=True,
                    )
                )
        unavail = list(result_payload.get("unavailable_sources") or [])
        if unavail:
            blocks.append(
                ErrorReportBlock(
                    error_code="UNAVAILABLE_SOURCES",
                    title="Some telemetry sources were unavailable",
                    detail=f"Unavailable sources: {', '.join(str(x) for x in unavail)}",
                    source="operations.overview",
                    recoverable=True,
                )
            )

    elif tool_name == "operations.department_metrics":
        raw_metrics = list(result_payload.get("metrics") or [])
        series = []
        for m in raw_metrics[:12]:
            if isinstance(m, dict) and isinstance(m.get("value"), (int, float)) and m["value"] > 0:
                series.append(BarChartPoint(label=str(m.get("label") or m.get("key") or "metric")[:40], value=float(m["value"])))
        cost_scope = str(result_payload.get("cost_scope") or "global_unattributed")
        dept_lbl = result_payload.get("department_filter") or "All departments"
        period_days = result_payload.get("period_days", 30)
        blocks.append(
            KpiRowBlock(
                title=f"Metrics scope ({dept_lbl})",
                items=[
                    KpiMetric(
                        label="Department scope",
                        value=str(dept_lbl),
                        detail=f"Last {period_days} day(s)",
                        tone="neutral",
                    ),
                    KpiMetric(
                        label="Cost attribution",
                        value=(
                            "Global (unattributed)"
                            if cost_scope == "global_unattributed"
                            else "Global totals"
                        ),
                        detail=(
                            "Provider & WhatsApp costs are not attributed per department."
                            if cost_scope == "global_unattributed"
                            else "Aggregated across all departments."
                        ),
                        tone="warning" if cost_scope == "global_unattributed" else "neutral",
                    ),
                ],
            )
        )
        blocks.append(
            BarChartBlock(
                title=f"Operations metrics ({period_days}d)",
                subtitle=f"Scope: {dept_lbl} · costs: {cost_scope}",
                series=series,
                empty_reason="No non-zero metrics returned for this scope/period." if not series else None,
            )
        )

    elif tool_name == "operations.channel_readiness":
        llm = dict(result_payload.get("llm") or {})
        email = dict(result_payload.get("email") or {})
        wa = dict(result_payload.get("whatsapp") or {})
        otp = dict(result_payload.get("phone_otp") or {})
        olostep = dict(result_payload.get("olostep") or {})
        voice = dict(result_payload.get("voice") or {})
        blocks.append(
            KpiRowBlock(
                title="Channel & provider readiness",
                items=[
                    KpiMetric(
                        label="LLM",
                        value="Configured" if llm.get("configured") else "Unconfigured",
                        detail=str(llm.get("provider") or ""),
                        tone="success" if llm.get("configured") else "warning",
                    ),
                    KpiMetric(
                        label="Email",
                        value=str(email.get("delivery_mode") or "disabled"),
                        detail=f"{email.get('connected_mailboxes', 0)}/{email.get('total_mailboxes', 0)} mailboxes",
                        tone="neutral" if email.get("delivery_mode") == "disabled" else "success",
                    ),
                    KpiMetric(
                        label="WhatsApp",
                        value="Sending" if wa.get("send_enabled") else ("Paused" if wa.get("enabled") else "Disabled"),
                        tone="success" if wa.get("send_enabled") else "neutral",
                    ),
                    KpiMetric(
                        label="Voice",
                        value=(
                            "Live"
                            if voice.get("live_calls_enabled")
                            else ("Ready (sends off)" if voice.get("elevenlabs_configured") else "Disabled")
                        ),
                        detail=(
                            f"DB unavailable"
                            if not voice.get("db_available")
                            else f"{sum((voice.get('call_counts_by_state') or {}).values())} calls logged"
                        ),
                        tone="neutral",
                    ),
                    KpiMetric(
                        label="Phone OTP / Olostep",
                        value=(
                            f"OTP {'on' if otp.get('send_enabled') else 'off'} · "
                            f"Olostep {olostep.get('readiness_status') or ('enabled (unverified)' if olostep.get('enabled') else ('configured (off)' if olostep.get('configured') else 'disabled'))}"
                        ),
                        detail=(
                            "Live Olostep access unverified"
                            if not olostep.get("live_access_verified")
                            else "Live Olostep access verified"
                        ),
                        tone="neutral",
                    ),
                ],
            )
        )
        errs = dict(result_payload.get("recent_delivery_errors") or {})
        err_series = [
            BarChartPoint(label=str(k), value=float(v))
            for k, v in sorted(errs.items())
            if isinstance(v, (int, float)) and v > 0
        ]
        blocks.append(
            BarChartBlock(
                title="Recent delivery errors by channel",
                unit="events",
                series=err_series,
                empty_reason="No delivery errors recorded in the loaded window." if not err_series else None,
            )
        )

    elif tool_name in {"workforce.list_workload", "workforce.compare_departments"}:
        wl = dict(result_payload.get("worker_liveness") or {})
        w_rows = [
            WorkforceTableRow(
                department_id=str(d["department_id"]),
                source_department_id=str(d["source_department_id"]),
                department_name=str(d["department_name"]),
                employee_status=str(d.get("employee_status") or "unconfigured"),
                published_revision=d.get("published_revision"),
                workforce_state=d.get("workforce_state", "unconfigured"),
                open_grievances=int(d.get("open_grievances") or 0),
                resolved_or_closed_grievances=int(d.get("resolved_or_closed_grievances") or 0),
                completed_jobs=int(d.get("completed_jobs") or 0),
                pending_jobs=int(d.get("pending_jobs") or 0),
                failed_jobs=int(d.get("failed_jobs") or 0),
                dead_letter_jobs=int(d.get("dead_letter_jobs") or 0),
                waiting_threads=int(d.get("waiting_threads") or 0),
                pending_approvals=int(d.get("pending_approvals") or 0),
                open_work_orders=int(d.get("open_work_orders") or 0),
                error_codes=list(d.get("error_codes") or [])[:10],
                completed_jobs_with_open_cases=bool(d.get("completed_jobs_with_open_cases")),
            )
            for d in (result_payload.get("departments") or [])[:28]
        ]
        blocks.append(
            WorkforceTableBlock(
                title="Department comparison" if tool_name == "workforce.compare_departments" else "Workforce workload",
                total=int(result_payload.get("total") or len(w_rows)),
                active_leases=int(wl.get("active_leases") or 0),
                heartbeat_status=wl.get("heartbeat_status", "missing"),
                latest_heartbeat_at=wl.get("latest_heartbeat_at"),
                rows=w_rows,
                note="COMPLETED workflow job does not imply a resolved grievance.",
            )
        )

    elif tool_name == "workforce.inspect_case" and result_payload.get("status") == "found":
        c = dict(result_payload.get("case") or {})
        th = dict(result_payload.get("thread") or {})
        wl = dict(result_payload.get("worker_liveness") or {})
        bl = dict(result_payload.get("blocker") or {})
        blocks.append(
            CaseTimelineBlock(
                tracking_ref=str(c.get("tracking_ref") or ""),
                department_code=str(c.get("source_department_id") or ""),
                case_status=str(c.get("status") or ""),
                case_version=int(c.get("version") or 1),
                priority=str(c.get("priority") or "MEDIUM"),
                thread_status=th.get("status"),
                epoch=th.get("epoch"),
                checkpoint_cursor=th.get("checkpoint_cursor"),
                active_leases=int(wl.get("active_leases") or 0),
                heartbeat_status=wl.get("heartbeat_status", "missing"),
                blocker_code=str(bl.get("code") or "NONE_DETECTED"),
                blocker_detail=str(bl.get("detail") or ""),
                next_permitted_action=str(bl.get("next_permitted_action") or ""),
                waits=[
                    CaseWaitItem(
                        wait_kind=str(w.get("wait_kind") or "EVENT"),
                        resume_event_kind=w.get("resume_event_kind"),
                        status=str(w.get("status") or ""),
                        wake_at=w.get("wake_at"),
                    )
                    for w in (result_payload.get("waits") or [])[:10]
                ],
                tool_steps=[
                    CaseToolStepItem(
                        tool_name=str(tl.get("tool_name") or ""),
                        status=str(tl.get("status") or ""),
                        duration_ms=tl.get("duration_ms"),
                        error_code=tl.get("error_code"),
                        created_at=tl.get("created_at"),
                    )
                    for tl in (result_payload.get("tool_timeline") or [])[:20]
                ],
                source_refs=list(result_payload.get("source_refs") or [])[:10],
            )
        )

    elif tool_name == "operations.propose_recovery" and result_payload.get("proposal_id"):
        snap = dict(result_payload.get("target_snapshot") or {})
        label = (
            str(snap.get("tracking_ref") or "")
            or str(snap.get("source_department_id") or "")
            or str(result_payload.get("target_id") or result_payload.get("case_ref") or "AI_JOBS")
        )
        blocks.append(
            RecoveryProposalCardBlock(
                proposal_id=str(result_payload["proposal_id"]),
                operation=str(result_payload.get("operation") or ""),
                status=result_payload.get("status", "PENDING"),
                content_sha256=str(result_payload.get("content_sha256") or ""),
                permissible=bool(result_payload.get("permissible", True)),
                blocked_reason=result_payload.get("blocked_reason"),
                target_label=label,
                case_version=snap.get("case_version"),
                impact_summary=str(result_payload.get("impact_summary") or ""),
                reason=str(result_payload.get("reason") or ""),
                approval_endpoint=str(result_payload.get("approval_endpoint") or ""),
                executed=bool(result_payload.get("executed", False)),
                worker_started=bool(result_payload.get("worker_started", False)),
            )
        )

    elif tool_name == "policy.compare_snapshots":
        v_from = str(result_payload.get("from_version") or "from")
        v_to = str(result_payload.get("to_version") or "to")
        if "from" in result_payload and "to" in result_payload:
            d1 = dict(result_payload["from"] or {})
            d2 = dict(result_payload["to"] or {})
            attrs = [
                ("Department", "responsible_department_id"),
                ("SLA days", "sla_days"),
                ("Requires human review", "requires_human_review"),
                ("Auto-resolution allowed", "auto_resolution_allowed"),
                ("Evidence mode", "evidence_mode"),
                ("Required fields", "required_fields"),
                ("Sensitive", "sensitive"),
                ("Identity hiding", "identity_hiding"),
                ("Escalation supervisor (h)", "escalation_supervisor_hours"),
                ("Escalation senior (h)", "escalation_senior_hours"),
            ]
            rows = []
            for label, key in attrs:
                lv, rv = _stringify(d1.get(key)), _stringify(d2.get(key))
                rows.append(
                    PolicyComparisonRow(
                        attribute=label, left_value=lv, right_value=rv, changed=(lv != rv)
                    )
                )
            blocks.append(
                PolicyComparisonBlock(
                    title=f"Policy comparison: {d1.get('category_id') or ''} @ {d1.get('taluka_name') or ''}",
                    left_label=v_from,
                    right_label=v_to,
                    rows=rows,
                )
            )
        else:
            c1 = dict(result_payload.get("from_counts") or {})
            c2 = dict(result_payload.get("to_counts") or {})
            rows = [
                PolicyComparisonRow(
                    attribute=k.replace("_", " ").capitalize(),
                    left_value=str(c1.get(k, 0)),
                    right_value=str(c2.get(k, 0)),
                    changed=(c1.get(k) != c2.get(k)),
                )
                for k in ("departments", "categories", "local_rules")
            ]
            blocks.append(
                PolicyComparisonBlock(
                    title=f"Snapshot comparison ({v_from} vs {v_to})",
                    left_label=v_from,
                    right_label=v_to,
                    rows=rows,
                    note=f"{len(result_payload.get('added_categories') or [])} category ID(s) added.",
                )
            )

    elif tool_name == "policy.explain_effective" and result_payload.get("category_id"):
        esc = dict(result_payload.get("post_trigger_escalation_hours") or {})
        esc_str = f"{esc.get('supervisor', 24)}h supervisor / {esc.get('senior', 12)}h senior (post-trigger)"
        taluka = result_payload.get("taluka_name")

        # NEVER fall back to effective values for master columns — show "unknown" if absent.
        master_dept = result_payload.get("base_department")
        eff_dept = result_payload.get("effective_department")
        master_dept_str = str(master_dept) if master_dept else "unknown"
        eff_dept_str = str(eff_dept) if eff_dept else (master_dept_str if not taluka else "unknown")

        master_sla = result_payload.get("master_sla_days")
        eff_sla = result_payload.get("effective_sla_days")
        master_sla_str = str(master_sla) if master_sla is not None else "unknown"
        eff_sla_str = str(eff_sla) if eff_sla is not None else (master_sla_str if not taluka else "unknown")

        master_rev = result_payload.get("master_requires_human_review")
        master_rev_str = "Yes" if master_rev is True else ("No" if master_rev is False else "unknown")
        eff_rev = result_payload.get("requires_human_review")
        eff_rev_str = "Yes" if eff_rev is True else ("No" if eff_rev is False else "unknown")

        rows = [
            PolicyComparisonRow(
                attribute="Department",
                left_value=master_dept_str,
                right_value=eff_dept_str,
                changed=(master_dept_str != eff_dept_str),
            ),
            PolicyComparisonRow(
                attribute="SLA days",
                left_value=master_sla_str,
                right_value=eff_sla_str,
                changed=(master_sla_str != eff_sla_str),
            ),
            PolicyComparisonRow(
                attribute="Requires human review",
                left_value=master_rev_str,
                right_value=eff_rev_str,
                changed=(master_rev_str != eff_rev_str),
            ),
            PolicyComparisonRow(
                attribute="Required fields",
                left_value=_stringify(result_payload.get("inherited_required_fields")),
                right_value=_stringify(result_payload.get("inherited_required_fields")),
                changed=False,
            ),
            PolicyComparisonRow(
                attribute="Evidence mode",
                left_value=str(result_payload.get("inherited_evidence_mode") or "unknown"),
                right_value=str(result_payload.get("inherited_evidence_mode") or "unknown"),
                changed=False,
            ),
            PolicyComparisonRow(
                attribute="Escalation clocks",
                left_value=esc_str,
                right_value=esc_str,
                changed=False,
            ),
        ]
        if result_payload.get("local_review_required_talukas"):
            rows.append(
                PolicyComparisonRow(
                    attribute="Local review talukas",
                    left_value="unknown taluka",
                    right_value=_stringify(result_payload.get("local_review_required_talukas")),
                    changed=True,
                )
            )
        blocks.append(
            PolicyComparisonBlock(
                title=f"Effective policy: {result_payload.get('category_id')} ({taluka or 'taluka omitted'})",
                left_label="Master policy",
                right_label=f"Effective ({taluka or 'conservative'})",
                rows=rows,
                note=redact_text(str(result_payload.get("note") or ""), max_len=240) or None,
            )
        )

    blocks.append(
        ToolSourcesBlock(
            tool_name=tool_name,
            outcome=outcome,
            duration_ms=duration_ms,
            source_refs=source_refs[:12],
            summary=f"{tool_name} ({outcome.lower()})",
        )
    )
    return validate_ui_blocks([b.model_dump(mode="json") for b in blocks])


def _annotate_historical_policy_card(blk: dict[str, Any]) -> dict[str, Any]:
    """Non-destructively label pre-fix `policy_comparison` cards missing separate master values."""
    if blk.get("left_label") != "Master policy":
        return blk
    rows = list(blk.get("rows") or [])
    tainted = False
    projected_rows: list[dict[str, Any]] = []
    for row in rows:
        if not isinstance(row, dict):
            projected_rows.append(row)
            continue
        lv = str(row.get("left_value") or "")
        rv = str(row.get("right_value") or "")
        changed = bool(row.get("changed"))
        if lv == "inherited" or (changed and lv == rv):
            tainted = True
            projected_rows.append({**row, "left_value": "unavailable (historical)"})
        else:
            projected_rows.append(row)
    if not tainted:
        return blk
    return {
        **blk,
        "historical_unverified": True,
        "rows": projected_rows,
        "note": (
            "Historical / unverified card from before master/effective separation was fixed; "
            "original history is preserved unchanged, and missing master values are shown as unavailable."
        ),
    }


def reconcile_session_config_diff_cards(
    messages: list[dict[str, Any]],
    live_proposals: dict[str, dict[str, Any]],
) -> list[dict[str, Any]]:
    """Deduplicate `config_diff_card` blocks, mark stale/historical cards, and annotate old policy cards.

    Older versions, duplicate cards for the same `(proposal_id, version, hash)`, and cards whose
    proposal is no longer PENDING/FAILED or whose hash no longer matches live state are marked
    `historical_only=True`, `is_latest=False`. Historical pre-fix `policy_comparison` cards are
    projected with `historical_unverified=True`. Zero stored history is mutated or deleted.
    """
    # Pass 1: find the last occurrence index of each (proposal_id, proposal_version, content_sha256)
    # and the highest proposal_version seen per proposal_id.
    latest_occ: dict[tuple[str, int, str], tuple[int, int]] = {}
    highest_ver_by_pid: dict[str, int] = {}
    for m_idx, msg in enumerate(messages):
        for b_idx, blk in enumerate(msg.get("ui_blocks") or []):
            if not isinstance(blk, dict) or blk.get("type") != "config_diff_card":
                continue
            pid = str(blk.get("proposal_id") or "")
            ver = int(blk.get("proposal_version") or 1)
            sha = str(blk.get("content_sha256") or "")
            latest_occ[(pid, ver, sha)] = (m_idx, b_idx)
            highest_ver_by_pid[pid] = max(highest_ver_by_pid.get(pid, 0), ver)
            live = live_proposals.get(pid)
            if live is not None:
                highest_ver_by_pid[pid] = max(
                    highest_ver_by_pid[pid], int(live.get("proposal_version") or 1)
                )

    reconciled: list[dict[str, Any]] = []
    for m_idx, msg in enumerate(messages):
        raw_blocks = list(msg.get("ui_blocks") or [])
        if not raw_blocks:
            reconciled.append(msg)
            continue
        next_blocks: list[dict[str, Any]] = []
        for b_idx, blk in enumerate(raw_blocks):
            if not isinstance(blk, dict):
                next_blocks.append(blk)
                continue
            if blk.get("type") == "policy_comparison":
                next_blocks.append(_annotate_historical_policy_card(blk))
                continue
            if blk.get("type") != "config_diff_card":
                next_blocks.append(blk)
                continue
            pid = str(blk.get("proposal_id") or "")
            ver = int(blk.get("proposal_version") or 1)
            sha = str(blk.get("content_sha256") or "")
            # Deduplicate identical (proposal_id, version, hash) cards — keep only the latest copy.
            if latest_occ.get((pid, ver, sha)) != (m_idx, b_idx):
                continue
            live = live_proposals.get(pid)
            live_ver = int(live.get("proposal_version") or ver) if live else ver
            live_sha = str(live.get("content_sha256") or sha) if live else sha
            live_status = str(live.get("status") or blk.get("status") or "PENDING") if live else str(blk.get("status") or "PENDING")
            max_ver = highest_ver_by_pid.get(pid, live_ver)

            is_exact_latest = (
                ver == max_ver
                and ver == live_ver
                and sha == live_sha
                and live_status in {"PENDING", "FAILED"}
            )
            superseded_by = max_ver if ver < max_ver else None
            updated_blk = {
                **blk,
                "status": live_status if (ver == live_ver and sha == live_sha) else blk.get("status", "PENDING"),
                "is_latest": is_exact_latest,
                "historical_only": not is_exact_latest,
                "superseded_by_version": superseded_by,
                "live_employee_untouched": live_status != "APPROVED",
            }
            next_blocks.append(updated_blk)
        reconciled.append({**msg, "ui_blocks": next_blocks})
    return reconciled
