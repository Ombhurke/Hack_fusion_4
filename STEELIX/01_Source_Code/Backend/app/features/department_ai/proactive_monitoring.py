"""D1 Stage 4 proactive agent monitoring, explainable SLA risk & recurring pattern layer.

Respects Developer 3 ownership of authoritative SLA calculation and escalation writes:
- Uses deterministic pre-filtering so an LLM is NEVER invoked for every grievance every cycle.
- Consumes official `data/source/mock_grievance_history.csv` strictly as advisory reference
  material; explicitly reports `insufficient_historical_evidence` when sample size < 3.
- Emits fail-closed G1 B6 compatible structured alert events (`visibility="staff_restricted"`).
"""

from __future__ import annotations

import csv
import hashlib
from dataclasses import dataclass, field
from datetime import UTC, datetime, timedelta
from pathlib import Path
from app.core.paths import resolve_repo_root
from typing import Any, Literal

from app.features.department_ai.classification_service import sanitize_safe_summary

TriggerType = Literal[
    "unassigned_threshold",
    "sla_breach_risk",
    "missing_progress",
    "unanswered_request",
    "missing_evidence",
    "related_incident",
    "repeated_failure",
    "citizen_dispute",
    "employee_unavailable",
    "recurring_pattern",
]

RiskLevel = Literal["LOW", "MEDIUM", "HIGH", "CRITICAL", "UNKNOWN"]

_DEFAULT_HISTORY_CSV = (
    resolve_repo_root() / "data" / "source" / "mock_grievance_history.csv"
)


@dataclass(frozen=True)
class ProactiveCaseSnapshot:
    grievance_id: str
    grievance_version: int
    department_id: str
    category_id: str
    status: str
    assigned_officer_id: str | None
    is_sensitive: bool
    identity_hiding: bool
    remaining_hours: float | None
    sla_total_hours: float | None
    hours_since_last_update: float = 0.0
    hours_unassigned: float = 0.0
    has_missing_evidence: bool = False
    has_related_incident: bool = False
    repeated_failure_count: int = 0
    has_open_dispute: bool = False
    employee_unavailable: bool = False
    unanswered_request_hours: float = 0.0
    recurring_pattern_count: int = 0
    locality: str = ""
    case_age_hours: float = 0.0
    pending_approvals_count: int | None = None
    unavailable_signals: tuple[str, ...] = ()


@dataclass(frozen=True)
class ProactiveTriggerCandidate:
    grievance_id: str
    grievance_version: int
    department_id: str
    triggers: tuple[TriggerType, ...]
    risk_level: RiskLevel
    requires_ai_investigation: bool
    dedup_key: str
    recommended_intervention: str
    risk_basis: str


@dataclass(frozen=True)
class SlaRiskAssessment:
    risk_level: RiskLevel
    remaining_hours: float | None
    risk_factors: tuple[str, ...]
    historical_sample_count: int
    historical_avg_resolution_days: float | None
    historical_evidence_sufficient: bool
    recommended_intervention: str
    evidence_limitations: str


@dataclass
class ProactiveCooldownRegistry:
    """In-process deduplication & cooldown gate preventing repeated LLM calls on unchanged cases."""

    cooldown_seconds: float = 900.0
    max_per_cycle: int = 5
    _seen: dict[str, datetime] = field(default_factory=dict)

    def should_dispatch(
        self, candidate: ProactiveTriggerCandidate, *, now: datetime | None = None
    ) -> bool:
        ts = now or datetime.now(UTC)
        last = self._seen.get(candidate.dedup_key)
        if last is not None and (ts - last) < timedelta(seconds=self.cooldown_seconds):
            return False
        self._seen[candidate.dedup_key] = ts
        return True


def _make_dedup_key(
    grievance_id: str, grievance_version: int, triggers: tuple[TriggerType, ...]
) -> str:
    raw = f"{grievance_id}:v{grievance_version}:{','.join(sorted(triggers))}"
    return hashlib.sha256(raw.encode()).hexdigest()[:24]


def evaluate_proactive_triggers(
    snapshot: ProactiveCaseSnapshot,
    *,
    unassigned_threshold_hours: float = 12.0,
    stale_progress_hours: float = 48.0,
    unanswered_hours_threshold: float = 24.0,
    sla_high_risk_ratio: float = 0.25,
) -> ProactiveTriggerCandidate:
    """Deterministic trigger evaluator (zero LLM calls)."""
    triggers: list[TriggerType] = []

    if snapshot.status in {"RESOLVED", "CLOSED"} and not snapshot.has_open_dispute:
        return ProactiveTriggerCandidate(
            grievance_id=snapshot.grievance_id,
            grievance_version=snapshot.grievance_version,
            department_id=snapshot.department_id,
            triggers=(),
            risk_level="LOW",
            requires_ai_investigation=False,
            dedup_key=_make_dedup_key(snapshot.grievance_id, snapshot.grievance_version, ()),
            recommended_intervention="No intervention required.",
            risk_basis="Terminal grievance status with no open dispute.",
        )

    if (
        snapshot.assigned_officer_id is None
        and snapshot.hours_unassigned >= unassigned_threshold_hours
    ):
        triggers.append("unassigned_threshold")

    if snapshot.remaining_hours is not None and snapshot.sla_total_hours:
        ratio = snapshot.remaining_hours / max(1.0, snapshot.sla_total_hours)
        if snapshot.remaining_hours <= 0 or ratio <= sla_high_risk_ratio:
            triggers.append("sla_breach_risk")

    if snapshot.hours_since_last_update >= stale_progress_hours:
        triggers.append("missing_progress")
    if snapshot.unanswered_request_hours >= unanswered_hours_threshold:
        triggers.append("unanswered_request")
    if snapshot.has_missing_evidence:
        triggers.append("missing_evidence")
    if snapshot.has_related_incident:
        triggers.append("related_incident")
    if snapshot.repeated_failure_count >= 2:
        triggers.append("repeated_failure")
    if snapshot.has_open_dispute:
        triggers.append("citizen_dispute")
    if snapshot.employee_unavailable:
        triggers.append("employee_unavailable")
    if snapshot.recurring_pattern_count >= 3:
        triggers.append("recurring_pattern")

    if not triggers:
        return ProactiveTriggerCandidate(
            grievance_id=snapshot.grievance_id,
            grievance_version=snapshot.grievance_version,
            department_id=snapshot.department_id,
            triggers=(),
            risk_level="LOW",
            requires_ai_investigation=False,
            dedup_key=_make_dedup_key(snapshot.grievance_id, snapshot.grievance_version, ()),
            recommended_intervention="Continue standard workflow monitoring.",
            risk_basis="Progressing within configured SLA and assignment thresholds.",
        )

    if snapshot.is_sensitive or snapshot.identity_hiding or "citizen_dispute" in triggers:
        risk_level: RiskLevel = "CRITICAL" if snapshot.is_sensitive else "HIGH"
    elif "sla_breach_risk" in triggers and (snapshot.remaining_hours or 0.0) <= 0:
        risk_level = "CRITICAL"
    elif "sla_breach_risk" in triggers or "repeated_failure" in triggers:
        risk_level = "HIGH"
    elif len(triggers) >= 2:
        risk_level = "HIGH"
    else:
        risk_level = "MEDIUM"

    if snapshot.is_sensitive or snapshot.identity_hiding:
        intervention = "Route immediately to authorized officer or admin for restricted human review."
    elif "employee_unavailable" in triggers:
        intervention = (
            "Flag queue for manual officer assignment (department AI employee unavailable)."
        )
    elif "sla_breach_risk" in triggers:
        intervention = "Investigate bottleneck and propose escalation or reassignment."
    elif "unassigned_threshold" in triggers:
        intervention = "Prepare assignment recommendation for authorized officer review."
    elif "missing_evidence" in triggers:
        intervention = "Draft citizen clarification request for missing evidence."
    else:
        intervention = "Initiate scoped department investigation and officer briefing."

    dedup_key = _make_dedup_key(snapshot.grievance_id, snapshot.grievance_version, tuple(triggers))
    return ProactiveTriggerCandidate(
        grievance_id=snapshot.grievance_id,
        grievance_version=snapshot.grievance_version,
        department_id=snapshot.department_id,
        triggers=tuple(triggers),
        risk_level=risk_level,
        requires_ai_investigation=True,
        dedup_key=dedup_key,
        recommended_intervention=intervention,
        risk_basis=f"Deterministic triggers matched: {', '.join(triggers)}.",
    )


def filter_monitoring_cycle(
    snapshots: list[ProactiveCaseSnapshot],
    *,
    registry: ProactiveCooldownRegistry,
    now: datetime | None = None,
) -> list[ProactiveTriggerCandidate]:
    """Deterministically filter & rate-limit cases requiring proactive AI investigation."""
    rank = {"CRITICAL": 0, "HIGH": 1, "UNKNOWN": 2, "MEDIUM": 2, "LOW": 3}
    candidates = [
        c
        for c in (evaluate_proactive_triggers(s) for s in snapshots)
        if c.requires_ai_investigation
    ]
    candidates.sort(key=lambda c: (rank[c.risk_level], c.grievance_id))
    selected: list[ProactiveTriggerCandidate] = []
    for cand in candidates:
        if len(selected) >= max(1, registry.max_per_cycle):
            break
        if registry.should_dispatch(cand, now=now):
            selected.append(cand)
    return selected


def assess_sla_risk(
    *,
    department_id: str,
    category_id: str,
    remaining_hours: float | None,
    sla_total_hours: float | None,
    case_age_hours: float | None = None,
    csv_path: Path | None = None,
) -> SlaRiskAssessment:
    """Explainable SLA risk assessment grounded in official mock_grievance_history.csv."""
    target = csv_path or _DEFAULT_HISTORY_CSV
    durations: list[float] = []
    dept_norm = department_id.strip().upper()
    cat_norm = category_id.strip().lower()
    if target.exists():
        with target.open("r", encoding="utf-8-sig", newline="") as fh:
            for row in csv.DictReader(fh):
                if str(row.get("department_id") or "").strip().upper() != dept_norm:
                    continue
                if str(row.get("category_id") or "").strip().lower() != cat_norm:
                    continue
                if str(row.get("status") or "").strip() not in {"Resolved", "Closed"}:
                    continue
                sub_s = str(row.get("submission_date") or "").strip()
                res_s = str(row.get("resolution_date") or "").strip()
                if not sub_s or not res_s:
                    continue
                try:
                    dt_sub = datetime.fromisoformat(sub_s[:10])
                    dt_res = datetime.fromisoformat(res_s[:10])
                    days = (dt_res - dt_sub).total_seconds() / 86400.0
                    if days >= 0:
                        durations.append(days)
                except ValueError:
                    continue

    factors: list[str] = []
    sufficient = len(durations) >= 3
    avg_days = round(sum(durations) / len(durations), 2) if sufficient else None
    if remaining_hours is None or sla_total_hours is None:
        # A07: Missing SLA metadata MUST report UNKNOWN honestly, never LOW risk.
        risk: RiskLevel = "UNKNOWN"
        factors.append("Authoritative SLA deadline or total window is unavailable.")
    elif remaining_hours <= 0:
        risk = "CRITICAL"
        factors.append("SLA deadline already exceeded.")
    elif remaining_hours <= sla_total_hours * 0.25:
        risk = "HIGH"
        factors.append("Less than 25% of SLA window remains.")
    elif avg_days is not None and (remaining_hours / 24.0) < avg_days:
        elapsed_days = (case_age_hours / 24.0) if case_age_hours is not None else 0.0
        est_remaining_historical = max(0.0, avg_days - elapsed_days)
        if (remaining_hours / 24.0) < est_remaining_historical:
            risk = "HIGH"
            factors.append(
                f"Remaining time ({remaining_hours / 24.0:.1f}d) is below estimated remaining "
                f"historical duration ({est_remaining_historical:.1f}d; avg total {avg_days}d, "
                f"case age {elapsed_days:.1f}d)."
            )
        else:
            risk = "MEDIUM"
            factors.append(
                f"Remaining time ({remaining_hours / 24.0:.1f}d) is tight relative to "
                f"historical total avg ({avg_days}d) after {elapsed_days:.1f}d elapsed."
            )
    else:
        risk = "LOW"
        factors.append("Remaining SLA window appears within normal bounds.")

    limitations = (
        f"Grounded in {len(durations)} comparable historical resolved record(s) "
        "(advisory only, not a calibrated probability)."
        if sufficient
        else f"Insufficient historical evidence ({len(durations)} comparable record(s); need >=3)."
    )
    intervention = (
        "Escalate to department officer or admin for immediate triage."
        if risk in {"CRITICAL", "HIGH"}
        else (
            "Verify authoritative SLA configuration before automated risk ranking."
            if risk == "UNKNOWN"
            else "Continue standard SLA monitoring."
        )
    )
    return SlaRiskAssessment(
        risk_level=risk,
        remaining_hours=remaining_hours,
        risk_factors=tuple(factors),
        historical_sample_count=len(durations),
        historical_avg_resolution_days=avg_days,
        historical_evidence_sufficient=sufficient,
        recommended_intervention=intervention,
        evidence_limitations=limitations,
    )


def detect_recurring_patterns(
    *,
    department_id: str,
    min_count: int = 3,
    csv_path: Path | None = None,
) -> list[dict[str, Any]]:
    """Aggregate recurring (category_id, locality) clusters strictly within one department."""
    target = csv_path or _DEFAULT_HISTORY_CSV
    if not target.exists():
        return []
    dept_norm = department_id.strip().upper()
    buckets: dict[tuple[str, str], list[str]] = {}
    with target.open("r", encoding="utf-8-sig", newline="") as fh:
        for row in csv.DictReader(fh):
            if str(row.get("department_id") or "").strip().upper() != dept_norm:
                continue
            sensitive = str(row.get("sensitive") or "").strip().lower() in {"true", "1", "yes"}
            identity_hiding = str(row.get("identity_hiding") or "").strip().lower() in {
                "true",
                "1",
                "yes",
            }
            if sensitive or identity_hiding:
                continue
            cat = str(row.get("category_id") or "").strip()
            loc = str(row.get("broad_location_locality") or "").strip()
            gid = str(row.get("grievance_id") or "").strip()
            if cat and loc and gid:
                buckets.setdefault((cat, loc), []).append(gid)
    patterns: list[dict[str, Any]] = []
    for (cat, loc), gids in buckets.items():
        if len(gids) >= min_count:
            patterns.append(
                {
                    "department_id": dept_norm,
                    "category_id": cat,
                    "locality": loc,
                    "frequency": len(gids),
                    "supporting_count": len(gids),
                    "confidence_limitation": (
                        "Frequency aggregation only; root cause requires field verification."
                    ),
                    "visibility": "staff_restricted",
                }
            )
    patterns.sort(key=lambda p: (-p["frequency"], p["category_id"], p["locality"]))
    return patterns


def build_proactive_alert_event(
    candidate: ProactiveTriggerCandidate,
    *,
    event_type: str = "proactive.risk_detected",
    parent_execution_id: str | None = None,
    action_status: str = "pending_review",
) -> dict[str, Any]:
    """Build a G1 B6 compatible fail-closed proactive alert event (no citizen PII)."""
    return {
        "event_id": candidate.dedup_key,
        "event_type": event_type,
        "agent_id": "d1-proactive-monitor",
        "source_triggers": list(candidate.triggers),
        "parent_execution_id": parent_execution_id,
        "timestamp": datetime.now(UTC).isoformat(),
        "risk_level": candidate.risk_level,
        "action_status": action_status,
        "requires_human_review": candidate.risk_level in {"HIGH", "CRITICAL"},
        "safe_summary": sanitize_safe_summary(candidate.risk_basis, max_len=200),
        "visibility": "staff_restricted",
    }
