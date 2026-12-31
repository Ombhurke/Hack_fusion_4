"""Pure deterministic policy evaluator and offline 24,000-row oracle (Dev A / A1).

Zero database writes, zero LLM calls, zero D002/default guessing.
Reuses `import_source_data` for V1 and `policy_update_service` for V2-V4.
"""

from __future__ import annotations

import csv
import hashlib
import json
import time
from collections import Counter
from dataclasses import dataclass, field
from datetime import date, datetime, timedelta
from pathlib import Path
from typing import Any

from app.db.seeds.import_source_data import load_and_validate_sources, parse_jurisdiction_mapping
from app.features.versioned_policy.contracts import (
    EffectivePolicyDecision,
    EvidenceMode,
    PriorityLevel,
    compute_snapshot_id,
)
from app.services.policy_update_service import (
    CategoryPolicyEntry,
    FieldDefinition,
    LocalRuleEntry,
    validate_policy_answers,
    validate_policy_snapshot_dir,
)

from app.core.paths import resolve_repo_root

REPO_ROOT = resolve_repo_root()
DEFAULT_DEMO_DATE = date(2026, 12, 29)
_PROTECTED_CATS_CACHE: dict[str, frozenset[str]] = {}


def get_authoritative_protected_category_ids(policy_version: str = "V4") -> frozenset[str]:
    """Return all category IDs marked sensitive OR identity_hiding in active policy files.

    Cached in memory so API/RAG/3D/grouping surfaces fail closed even if BOTH
    app.grievances and app.category_master DB flags drift (e.g. C005).
    """
    tag = (policy_version or "V4").strip().upper()
    cached = _PROTECTED_CATS_CACHE.get(tag)
    if cached is not None:
        return cached
    snap = load_policy_snapshot(tag)
    protected = frozenset(
        str(c.category_id).strip().upper()
        for c in snap.categories.values()
        if bool(c.sensitive) or bool(c.identity_hiding)
    )
    _PROTECTED_CATS_CACHE[tag] = protected
    return protected


@dataclass(frozen=True)
class LoadedPolicySnapshot:
    """Immutable in-memory indexed snapshot ready for deterministic evaluation."""

    snapshot_id: str
    version_tag: str
    manifest_sha256: str
    departments: dict[str, dict[str, Any]]
    allowed_talukas_lower: frozenset[str]
    categories: dict[str, CategoryPolicyEntry]
    fields: dict[str, FieldDefinition]
    local_rules: dict[tuple[str, str], LocalRuleEntry]


@dataclass
class PolicyOracleSummary:
    """Aggregate summary of running a snapshot offline against a `policy_cases.csv` fixture."""

    version_tag: str
    snapshot_id: str
    csv_path: str
    demo_date: str
    total_rows: int = 0
    new_count: int = 0
    open_count: int = 0
    resolved_count: int = 0
    invalid_category_count: int = 0
    out_of_scope_count: int = 0
    needs_clarification_count: int = 0
    local_rule_hit_count: int = 0
    requires_human_review_count: int = 0
    sensitive_count: int = 0
    identity_hiding_count: int = 0
    missing_or_invalid_fields_cases: int = 0
    overdue_open_count: int = 0
    overdue_total_count: int = 0
    evidence_mode_counts: dict[str, int] = field(default_factory=dict)
    department_counts: dict[str, int] = field(default_factory=dict)
    parse_errors: list[str] = field(default_factory=list)
    elapsed_ms: float = 0.0

    def to_dict(self) -> dict[str, Any]:
        return {
            "version_tag": self.version_tag,
            "snapshot_id": self.snapshot_id,
            "csv_path": self.csv_path,
            "demo_date": self.demo_date,
            "total_rows": self.total_rows,
            "new_count": self.new_count,
            "open_count": self.open_count,
            "resolved_count": self.resolved_count,
            "invalid_category_count": self.invalid_category_count,
            "out_of_scope_count": self.out_of_scope_count,
            "needs_clarification_count": self.needs_clarification_count,
            "local_rule_hit_count": self.local_rule_hit_count,
            "requires_human_review_count": self.requires_human_review_count,
            "sensitive_count": self.sensitive_count,
            "identity_hiding_count": self.identity_hiding_count,
            "missing_or_invalid_fields_cases": self.missing_or_invalid_fields_cases,
            "overdue_open_count": self.overdue_open_count,
            "overdue_total_count": self.overdue_total_count,
            "evidence_mode_counts": self.evidence_mode_counts,
            "department_counts": self.department_counts,
            "parse_errors": self.parse_errors,
            "elapsed_ms": round(self.elapsed_ms, 2),
        }


def load_policy_snapshot(
    version_tag: str,
    *,
    repo_root: Path = REPO_ROOT,
    policy_updates_dir: Path | None = None,
) -> LoadedPolicySnapshot:
    """Load and index V1, V2, V3, or V4 into an immutable `LoadedPolicySnapshot`."""
    tag = version_tag.strip().upper()
    if tag == "V1":
        summary, parsed = load_and_validate_sources(repo_root=repo_root)
        file_shas = {k: v.sha256 for k, v in sorted(summary.datasets.items())}
        combined = "|".join(f"{k}:{v}" for k, v in file_shas.items())
        manifest_sha = hashlib.sha256(combined.encode("utf-8")).hexdigest()

        depts: dict[str, dict[str, Any]] = {}
        all_talukas: set[str] = set()
        for row in parsed["department_directory"]:
            did = str(row["department_id"]).strip().upper()
            talukas = parse_jurisdiction_mapping(row["jurisdiction_mapping"])
            all_talukas.update(t.lower() for t in talukas)
            depts[did] = {
                "department_id": did,
                "department_name": row["department_name"],
                "mock_webhook_id": row["mock_webhook_id"],
                "talukas_lower": frozenset(t.lower() for t in talukas),
            }

        cats: dict[str, CategoryPolicyEntry] = {}
        for row in parsed["category_master"]:
            cid = str(row["category_id"]).strip().upper()
            cats[cid] = CategoryPolicyEntry(
                category_id=cid,
                category=row["category"],
                subcategory=row["subcategory"],
                responsible_department_id=str(row["responsible_department_id"]).strip().upper(),
                responsible_department=row["responsible_department"],
                default_assignee=row["default_assignee"],
                sla_days=int(row["sla_days"]),
                sensitive=row["sensitive"] == "True",
                identity_hiding=row["identity_hiding"] == "True",
                default_priority=str(row["default_priority"]).strip().upper(),
                auto_resolution_allowed=row["auto_resolution_allowed"] == "True",
                policy_note=row["policy_note"],
                required_fields=(),
                evidence_mode=None,
                escalation_supervisor_hours=24,
                escalation_senior_hours=12,
            )

        return LoadedPolicySnapshot(
            snapshot_id=compute_snapshot_id("V1", manifest_sha),
            version_tag="V1",
            manifest_sha256=manifest_sha,
            departments=depts,
            allowed_talukas_lower=frozenset(all_talukas),
            categories=cats,
            fields={},
            local_rules={},
        )

    base_dir = policy_updates_dir or (repo_root / "HackFusion_Policy_Updates")
    validated = validate_policy_snapshot_dir(base_dir / tag, version_tag=tag, dry_run=True)
    if not validated.report.valid:
        raise ValueError(
            f"Policy snapshot '{tag}' failed validation: {'; '.join(validated.report.errors)}"
        )

    depts = {}
    all_talukas = set()
    for d in validated.departments:
        did = str(d["department_id"]).upper()
        tset = frozenset(t.lower() for t in d["talukas"])
        all_talukas.update(tset)
        depts[did] = {
            **d,
            "talukas_lower": tset,
        }

    return LoadedPolicySnapshot(
        snapshot_id=compute_snapshot_id(tag, validated.report.manifest_sha256),
        version_tag=tag,
        manifest_sha256=validated.report.manifest_sha256,
        departments=depts,
        allowed_talukas_lower=frozenset(all_talukas),
        categories={c.category_id: c for c in validated.categories},
        fields={f.field_id: f for f in validated.fields},
        local_rules={(r.category_id, r.taluka.lower()): r for r in validated.local_rules},
    )


def evaluate_effective_policy(
    snapshot: LoadedPolicySnapshot,
    *,
    category_id: str,
    taluka_name: str | None,
    submitted_date: date | None = None,
    answers: dict[str, Any] | None = None,
) -> EffectivePolicyDecision:
    """Compute the authoritative `EffectivePolicyDecision` with zero silent fallbacks."""
    cid = (category_id or "").strip().upper()
    clean_taluka = " ".join((taluka_name or "").strip().split())
    if isinstance(submitted_date, datetime):
        submitted_date = submitted_date.date()

    cat = snapshot.categories.get(cid)
    if cat is None:
        return EffectivePolicyDecision(
            snapshot_id=snapshot.snapshot_id,
            policy_version=snapshot.version_tag,
            decision_status="INVALID_CATEGORY",
            category_id=cid or "UNKNOWN",
            taluka_name=clean_taluka or None,
            submitted_date=submitted_date,
            auto_resolution_allowed=False,
            requires_human_review=True,
            reason_codes=("INVALID_CATEGORY_ID",),
            explanation=(
                f"Category '{cid or 'MISSING'}' is not present in policy "
                f"{snapshot.version_tag}."
            ),
        )

    if not clean_taluka:
        return EffectivePolicyDecision(
            snapshot_id=snapshot.snapshot_id,
            policy_version=snapshot.version_tag,
            decision_status="NEEDS_CLARIFICATION",
            category_id=cat.category_id,
            category_name=cat.category,
            subcategory=cat.subcategory,
            submitted_date=submitted_date,
            sensitive=cat.sensitive,
            identity_hiding=cat.identity_hiding,
            auto_resolution_allowed=False,
            requires_human_review=True,
            required_fields=cat.required_fields,
            evidence_mode=cat.evidence_mode,  # type: ignore[arg-type]
            escalation_supervisor_hours=cat.escalation_supervisor_hours,
            escalation_senior_hours=cat.escalation_senior_hours,
            reason_codes=("MISSING_TALUKA",),
            explanation="Taluka is required before routing and SLA evaluation can proceed.",
        )

    taluka_key = clean_taluka.lower()
    if taluka_key not in snapshot.allowed_talukas_lower:
        return EffectivePolicyDecision(
            snapshot_id=snapshot.snapshot_id,
            policy_version=snapshot.version_tag,
            decision_status="OUT_OF_SCOPE",
            category_id=cat.category_id,
            category_name=cat.category,
            subcategory=cat.subcategory,
            taluka_name=clean_taluka,
            submitted_date=submitted_date,
            sensitive=cat.sensitive,
            identity_hiding=cat.identity_hiding,
            auto_resolution_allowed=False,
            requires_human_review=True,
            required_fields=cat.required_fields,
            evidence_mode=cat.evidence_mode,  # type: ignore[arg-type]
            escalation_supervisor_hours=cat.escalation_supervisor_hours,
            escalation_senior_hours=cat.escalation_senior_hours,
            reason_codes=("OUT_OF_SCOPE_TALUKA",),
            explanation=(
                f"Taluka '{clean_taluka}' is outside the authorized scope of "
                f"policy {snapshot.version_tag}."
            ),
        )

    reasons: list[str] = ["MASTER_CATEGORY_MATCHED"]
    lr = snapshot.local_rules.get((cat.category_id, taluka_key))
    if lr is not None:
        eff_dept_id = lr.department_id
        eff_sla_days = lr.sla_days
        lr_applied = True
        lr_require_review = lr.require_review
        reasons.append("LOCAL_RULE_OVERRIDE")
        if lr.require_review:
            reasons.append("LOCAL_RULE_REQUIRES_REVIEW")
    else:
        eff_dept_id = cat.responsible_department_id
        eff_sla_days = cat.sla_days
        lr_applied = False
        lr_require_review = False

    dept = snapshot.departments.get(eff_dept_id)
    if dept is None:
        raise ValueError(
            f"Broken snapshot integrity in {snapshot.version_tag}: "
            f"department '{eff_dept_id}' missing."
        )

    if cat.sensitive:
        reasons.append("SENSITIVE_PROTECTION")
    if cat.identity_hiding:
        reasons.append("IDENTITY_HIDING_ENABLED")
    if not cat.auto_resolution_allowed:
        reasons.append("MASTER_REQUIRES_HUMAN_REVIEW")

    # Local rule `require_review=False` NEVER removes master protections.
    eff_auto_allowed = (
        cat.auto_resolution_allowed
        and not cat.sensitive
        and not cat.identity_hiding
        and not lr_require_review
    )
    eff_requires_review = not eff_auto_allowed

    field_errors = (
        tuple(validate_policy_answers(cat.required_fields, snapshot.fields, answers))
        if cat.required_fields
        else ()
    )
    if field_errors:
        reasons.append("MISSING_OR_INVALID_REQUIRED_FIELDS")

    due_date = (
        submitted_date + timedelta(days=eff_sla_days)
        if submitted_date is not None
        else None
    )

    ev_mode: EvidenceMode | None = cat.evidence_mode  # type: ignore[assignment]
    prio: PriorityLevel | None = cat.default_priority  # type: ignore[assignment]

    return EffectivePolicyDecision(
        snapshot_id=snapshot.snapshot_id,
        policy_version=snapshot.version_tag,
        decision_status="RESOLVED",
        category_id=cat.category_id,
        category_name=cat.category,
        subcategory=cat.subcategory,
        responsible_department_id=eff_dept_id,
        department_name=str(dept["department_name"]),
        mock_webhook_id=str(dept.get("mock_webhook_id") or "") or None,
        taluka_name=clean_taluka,
        submitted_date=submitted_date,
        sla_days=eff_sla_days,
        due_date=due_date,
        default_priority=prio,
        local_rule_applied=lr_applied,
        local_rule_require_review=lr_require_review,
        sensitive=cat.sensitive,
        identity_hiding=cat.identity_hiding,
        auto_resolution_allowed=eff_auto_allowed,
        requires_human_review=eff_requires_review,
        required_fields=cat.required_fields,
        missing_or_invalid_fields=field_errors,
        evidence_mode=ev_mode,
        escalation_supervisor_hours=cat.escalation_supervisor_hours,
        escalation_senior_hours=cat.escalation_senior_hours,
        reason_codes=tuple(reasons),
        explanation=(
            f"{snapshot.version_tag} routed {cat.category_id} ({clean_taluka}) to "
            f"{eff_dept_id} with SLA {eff_sla_days}d"
            + (" via local rule override" if lr_applied else " via master default")
            + (" (human review required)" if eff_requires_review else "")
            + "."
        ),
    )


def evaluate_policy_cases_csv(
    snapshot: LoadedPolicySnapshot,
    csv_path: Path,
    *,
    demo_date: date = DEFAULT_DEMO_DATE,
) -> PolicyOracleSummary:
    """Run offline deterministic policy oracle across every row of `policy_cases.csv`."""
    started = time.perf_counter()
    summary = PolicyOracleSummary(
        version_tag=snapshot.version_tag,
        snapshot_id=snapshot.snapshot_id,
        csv_path=str(csv_path.resolve()),
        demo_date=demo_date.isoformat(),
    )
    ev_counts: Counter[str] = Counter()
    dept_counts: Counter[str] = Counter()

    with csv_path.open("r", encoding="utf-8-sig", newline="") as fh:
        reader = csv.DictReader(fh)
        for idx, row in enumerate(reader, start=2):
            summary.total_rows += 1
            state = (row.get("state") or "").strip().upper()
            if state == "NEW":
                summary.new_count += 1
            elif state == "OPEN":
                summary.open_count += 1

            raw_date = (row.get("submitted_on") or "").strip()
            try:
                submitted = date.fromisoformat(raw_date)
            except ValueError:
                summary.parse_errors.append(f"row {idx}: invalid submitted_on '{raw_date}'")
                continue

            raw_ans = (row.get("answers_json") or "").strip()
            try:
                parsed_ans = json.loads(raw_ans) if raw_ans else {}
                if not isinstance(parsed_ans, dict):
                    raise ValueError("answers_json is not a JSON object")
            except (json.JSONDecodeError, ValueError) as exc:
                summary.parse_errors.append(f"row {idx}: invalid answers_json ({exc})")
                continue

            decision = evaluate_effective_policy(
                snapshot,
                category_id=row.get("category_id") or "",
                taluka_name=row.get("taluka") or "",
                submitted_date=submitted,
                answers=parsed_ans,
            )

            if decision.decision_status == "RESOLVED":
                summary.resolved_count += 1
            elif decision.decision_status == "INVALID_CATEGORY":
                summary.invalid_category_count += 1
            elif decision.decision_status == "OUT_OF_SCOPE":
                summary.out_of_scope_count += 1
            elif decision.decision_status == "NEEDS_CLARIFICATION":
                summary.needs_clarification_count += 1

            if decision.local_rule_applied:
                summary.local_rule_hit_count += 1
            if decision.requires_human_review:
                summary.requires_human_review_count += 1
            if decision.sensitive:
                summary.sensitive_count += 1
            if decision.identity_hiding:
                summary.identity_hiding_count += 1
            if decision.missing_or_invalid_fields:
                summary.missing_or_invalid_fields_cases += 1
            if decision.due_date is not None and decision.due_date < demo_date:
                summary.overdue_total_count += 1
                if state == "OPEN":
                    summary.overdue_open_count += 1

            ev_counts[decision.evidence_mode or "legacy_default"] += 1
            if decision.responsible_department_id:
                dept_counts[decision.responsible_department_id] += 1

    summary.evidence_mode_counts = dict(sorted(ev_counts.items()))
    summary.department_counts = dict(sorted(dept_counts.items()))
    summary.elapsed_ms = (time.perf_counter() - started) * 1000.0
    return summary
