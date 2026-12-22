"""D1 Batch B Services: Controlled Feedback, Predictive Intelligence & Safe Playground.

All capabilities enforce strict boundaries:
- Feedback NEVER automatically modifies prompts, policies, model weights, or authority.
- Predictive intelligence enforces minimum cell threshold (>=3), explicit sample sizes, and
  discloses limitations without claiming causation from correlation.
- Safe Testing Playground runs in strict sandbox mode: zero grievance writes, zero
  assignments, zero notifications, and zero production approval creation.
"""

from __future__ import annotations

import csv
import uuid
from collections import Counter, defaultdict
from dataclasses import dataclass, field
from datetime import UTC, datetime
from pathlib import Path
from typing import Any, Literal

from app.features.ai_case.guardrails import redact_secrets
from app.features.department_ai.agent_memory import MemoryRecord, ScopedDepartmentMemoryStore
from app.features.department_ai.historical_case_retrieval import search_historical_grievances
from app.features.department_ai.official_directory import official_department_map


def _dept_display_name(code: str) -> str:
    rec = official_department_map().get(code.strip().upper())
    return rec.department_name if rec else code.strip().upper()


FeedbackKind = Literal[
    "helpful",
    "unhelpful",
    "incorrect_classification",
    "incorrect_recommendation",
    "missing_information",
    "unsupported_claim",
    "incorrect_source",
]

_DEFAULT_HISTORY_CSV = (
    Path(__file__).resolve().parents[4] / "data" / "source" / "mock_grievance_history.csv"
)


@dataclass(frozen=True)
class AgentFeedbackRecord:
    feedback_id: str
    department_id: str
    recommendation_id: str
    execution_id: str | None
    kind: FeedbackKind
    comment: str
    suggested_correction: str | None
    rejection_reason: str | None
    submitted_by_user_id: str
    source_refs: tuple[str, ...] = ()
    promoted_to_memory_id: str | None = None
    created_at: str = field(default_factory=lambda: datetime.now(UTC).isoformat())


class AgentFeedbackStore:
    """In-memory feedback ledger with explicit promotion gate into ScopedDepartmentMemoryStore."""

    def __init__(self, memory_store: ScopedDepartmentMemoryStore | None = None) -> None:
        self._items: dict[str, AgentFeedbackRecord] = {}
        self._memory = memory_store or ScopedDepartmentMemoryStore()

    def submit(
        self,
        *,
        department_id: str,
        recommendation_id: str,
        kind: FeedbackKind,
        comment: str,
        submitted_by_user_id: str,
        execution_id: str | None = None,
        suggested_correction: str | None = None,
        rejection_reason: str | None = None,
        source_refs: tuple[str, ...] = (),
    ) -> AgentFeedbackRecord:
        fid = f"fb-{uuid.uuid4().hex[:12]}"
        rec = AgentFeedbackRecord(
            feedback_id=fid,
            department_id=department_id.strip().upper(),
            recommendation_id=recommendation_id.strip(),
            execution_id=execution_id,
            kind=kind,
            comment=redact_secrets(comment).strip()[:1000],
            suggested_correction=(
                redact_secrets(suggested_correction).strip()[:1000]
                if suggested_correction
                else None
            ),
            rejection_reason=(
                redact_secrets(rejection_reason).strip()[:500] if rejection_reason else None
            ),
            submitted_by_user_id=submitted_by_user_id,
            source_refs=source_refs,
        )
        self._items[fid] = rec
        # Store strictly as untrusted `unverified_feedback` until explicitly approved.
        self._memory.add(
            MemoryRecord(
                memory_id=fid,
                category="working_memory",
                trust_tier="unverified_feedback",
                department_id=rec.department_id,
                case_id=None,
                case_version=None,
                content=rec.suggested_correction or rec.comment,
                source_ref=f"feedback:{fid}",
                is_approved=False,
            )
        )
        return rec

    def list_items(self, *, department_id: str | None = None) -> list[AgentFeedbackRecord]:
        dept_norm = department_id.strip().upper() if department_id else None
        return [
            r for r in self._items.values() if dept_norm is None or r.department_id == dept_norm
        ]

    def analytics(self, *, department_id: str | None = None) -> dict[str, Any]:
        items = self.list_items(department_id=department_id)
        by_kind = Counter(r.kind for r in items)
        promoted = sum(1 for r in items if r.promoted_to_memory_id is not None)
        return {
            "total_feedback": len(items),
            "by_kind": dict(by_kind),
            "promoted_count": promoted,
            "pending_review_count": len(items) - promoted,
            "auto_training_enabled": False,
            "note": (
                "Feedback is reviewed manually before promotion to departmental reference "
                "knowledge; prompts, policies, and model weights are never auto-modified."
            ),
        }

    def promote(
        self,
        *,
        feedback_id: str,
        approver_role: str,
        department_id: str,
    ) -> AgentFeedbackRecord:
        if approver_role not in {"supervisor", "admin"}:
            raise PermissionError("Only supervisor or admin may promote feedback.")
        rec = self._items.get(feedback_id)
        if rec is None:
            raise KeyError(f"Feedback record '{feedback_id}' not found.")
        if rec.department_id != department_id.strip().upper():
            raise PermissionError("Cross-department feedback promotion is forbidden.")
        promoted = self._memory.promote_approved_feedback(
            memory_id=rec.feedback_id,
            department_id=rec.department_id,
            approver_role=approver_role,
            source_ref=f"approved_feedback:{rec.feedback_id}",
        )
        updated = AgentFeedbackRecord(
            **{
                **rec.__dict__,
                "promoted_to_memory_id": promoted.memory_id if promoted else None,
            }
        )
        self._items[feedback_id] = updated
        return updated


def compute_predictive_district_intelligence(
    *,
    department_id: str | None = None,
    min_cell_threshold: int = 3,
    csv_path: Path | None = None,
) -> dict[str, Any]:
    """Compute privacy-safe district intelligence from official mock_grievance_history.csv."""
    target = csv_path or _DEFAULT_HISTORY_CSV
    if not target.exists():
        return {
            "data_available": False,
            "sample_size": 0,
            "time_window": None,
            "department_filter": department_id,
            "recurring_categories": [],
            "safe_locality_clusters": [],
            "avg_resolution_days_by_department": {},
            "limitations": "Official historical dataset file is unavailable.",
        }

    dept_norm = department_id.strip().upper() if department_id else None
    cat_counts: Counter[str] = Counter()
    loc_counts: Counter[tuple[str, str]] = Counter()
    dept_durations: dict[str, list[float]] = defaultdict(list)
    dates: list[str] = []
    total = 0

    with target.open("r", encoding="utf-8-sig", newline="") as fh:
        for row in csv.DictReader(fh):
            row_dept = str(row.get("department_id") or "").strip().upper()
            if dept_norm and row_dept != dept_norm:
                continue
            sensitive = str(row.get("sensitive") or "").strip().lower() in {"true", "1", "yes"}
            identity_hiding = str(row.get("identity_hiding") or "").strip().lower() in {
                "true",
                "1",
                "yes",
            }
            if sensitive or identity_hiding:
                continue
            total += 1
            cat = str(row.get("category_id") or "").strip()
            loc = str(row.get("broad_location_locality") or "").strip()
            sub_s = str(row.get("submission_date") or "").strip()
            res_s = str(row.get("resolution_date") or "").strip()
            if sub_s:
                dates.append(sub_s[:10])
            if cat:
                cat_counts[cat] += 1
            if cat and loc:
                loc_counts[(row_dept, loc)] += 1
            if sub_s and res_s:
                try:
                    dt_sub = datetime.fromisoformat(sub_s[:10])
                    dt_res = datetime.fromisoformat(res_s[:10])
                    days = (dt_res - dt_sub).total_seconds() / 86400.0
                    if days >= 0:
                        dept_durations[row_dept].append(days)
                except ValueError:
                    pass

    safe_clusters = [
        {
            "department_code": d,
            "department_name": _dept_display_name(d),
            "locality": loc,
            "observed_frequency": cnt,
            "recommended_next_investigation": (
                "Inspect recurring field root cause before next SLA cycle."
            ),
        }
        for (d, loc), cnt in loc_counts.most_common(12)
        if cnt >= max(3, min_cell_threshold)
    ]
    avg_by_dept = {
        d: {
            "avg_resolution_days": round(sum(vals) / len(vals), 2),
            "sample_size": len(vals),
            "sufficient_sample": len(vals) >= 3,
        }
        for d, vals in sorted(dept_durations.items())
        if len(vals) >= 3
    }
    return {
        "data_available": total > 0,
        "sample_size": total,
        "time_window": {"from": min(dates), "to": max(dates)} if dates else None,
        "department_filter": dept_norm,
        "recurring_categories": [
            {"category_id": c, "observed_frequency": cnt}
            for c, cnt in cat_counts.most_common(10)
            if cnt >= max(3, min_cell_threshold)
        ],
        "safe_locality_clusters": safe_clusters,
        "avg_resolution_days_by_department": avg_by_dept,
        "min_cell_threshold": max(3, min_cell_threshold),
        "limitations": (
            "Aggregated from non-sensitive official synthetic historical records. "
            "Small cells (< threshold) are suppressed. Correlations do not establish causation."
        ),
    }


def run_safe_playground_preview(
    *,
    department_code: str,
    employee_name: str,
    synthetic_complaint: str,
    language: str = "en",
    investigation_objective: str = "",
    permitted_tools: list[str] | None = None,
    require_approval_for_writes: bool = True,
) -> dict[str, Any]:
    """Sandbox preview for Department AI Studio — zero DB writes, assignments, or alerts."""
    dept_norm = department_code.strip().upper()
    # D1-28: None = default read-only tools; [] = strictly ZERO tools (never auto-grant).
    if permitted_tools is None:
        tools = ["case.get", "knowledge.retrieve", "history.search"]
    else:
        tools = [str(t).strip() for t in permitted_tools if str(t).strip()]
    hist_hits = (
        search_historical_grievances(
            department_id=dept_norm,
            query=synthetic_complaint,
            top_k=3,
        )
        if "history.search" in tools
        else []
    )
    proposed_tools: list[str] = []
    for candidate_tool in ("case.get", "knowledge.retrieve", "history.search"):
        if candidate_tool in tools:
            proposed_tools.append(candidate_tool)

    write_tools = [t for t in tools if t.startswith("status.") or t.startswith("assignment.")]
    return {
        "sandbox_mode": True,
        "label": (
            "DRY-RUN SANDBOX PREVIEW — No real grievance, assignment, or notification created."
        ),
        "department_code": dept_norm,
        "department_name": _dept_display_name(dept_norm),
        "employee_name": employee_name.strip() or "Department AI Employee",
        "language": language,
        "investigation_objective": (
            investigation_objective.strip()
            or "Analyze synthetic complaint and preview tool/approval decisions."
        ),
        "available_tools": tools,
        "tool_selection_preview": proposed_tools,
        "approval_gated_tools": write_tools if require_approval_for_writes else [],
        "historical_reference_preview": [
            {
                "grievance_id": h.grievance_id,
                "category_id": h.category_id,
                "score": h.score,
                "retrieval_mode": h.retrieval_mode,
                "is_authoritative_policy": False,
            }
            for h in hist_hits
        ],
        "side_effects_blocked": [
            "grievance_mutation",
            "staff_assignment",
            "external_notification",
            "production_approval_creation",
            "cross_department_knowledge_access",
        ],
    }


_DEFAULT_FEEDBACK_STORE = AgentFeedbackStore()


def get_default_feedback_store() -> AgentFeedbackStore:
    return _DEFAULT_FEEDBACK_STORE
