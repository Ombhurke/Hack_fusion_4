"""Deterministic policy diff engine and read-only impact simulator (Dev A / A2).

Produces exact category/local-rule diffs and dry-run impact metrics across lab
fixtures or read-only open case snapshots with ZERO database or provider side effects.
"""

from __future__ import annotations

import csv
import json
from collections.abc import Iterable, Mapping
from datetime import date, datetime
from pathlib import Path
from typing import Any

from app.features.versioned_policy.contracts import (
    PolicyDiffEntry,
    PolicyImpactSimulationResult,
)
from app.features.versioned_policy.evaluator import (
    DEFAULT_DEMO_DATE,
    LoadedPolicySnapshot,
    evaluate_effective_policy,
)

_CATEGORY_DIFF_FIELDS = (
    "responsible_department_id",
    "sla_days",
    "sensitive",
    "identity_hiding",
    "default_priority",
    "auto_resolution_allowed",
    "required_fields",
    "evidence_mode",
    "escalation_supervisor_hours",
    "escalation_senior_hours",
)

_LOCAL_RULE_DIFF_FIELDS = (
    "department_id",
    "sla_days",
    "require_review",
)


def _cat_to_dict(cat: Any) -> dict[str, Any]:
    return {
        "responsible_department_id": cat.responsible_department_id,
        "sla_days": cat.sla_days,
        "sensitive": cat.sensitive,
        "identity_hiding": cat.identity_hiding,
        "default_priority": cat.default_priority,
        "auto_resolution_allowed": cat.auto_resolution_allowed,
        "required_fields": list(cat.required_fields),
        "evidence_mode": cat.evidence_mode,
        "escalation_supervisor_hours": cat.escalation_supervisor_hours,
        "escalation_senior_hours": cat.escalation_senior_hours,
    }


def _lr_to_dict(lr: Any) -> dict[str, Any]:
    return {
        "department_id": lr.department_id,
        "sla_days": lr.sla_days,
        "require_review": lr.require_review,
    }


def diff_policy_snapshots(
    from_snapshot: LoadedPolicySnapshot,
    to_snapshot: LoadedPolicySnapshot,
) -> tuple[PolicyDiffEntry, ...]:
    """Compute exact deterministic diffs for category master and local taluka rules."""
    entries: list[PolicyDiffEntry] = []

    all_cat_ids = sorted(set(from_snapshot.categories) | set(to_snapshot.categories))
    for cid in all_cat_ids:
        before_c = from_snapshot.categories.get(cid)
        after_c = to_snapshot.categories.get(cid)
        if before_c is None and after_c is not None:
            entries.append(
                PolicyDiffEntry(
                    category_id=cid,
                    change_type="ADDED",
                    changed_fields=_CATEGORY_DIFF_FIELDS,
                    before={},
                    after=_cat_to_dict(after_c),
                    reason=(
                        f"Added category {cid} routed to "
                        f"{after_c.responsible_department_id} (SLA {after_c.sla_days}d)."
                    ),
                )
            )
        elif before_c is not None and after_c is None:
            entries.append(
                PolicyDiffEntry(
                    category_id=cid,
                    change_type="REMOVED",
                    changed_fields=_CATEGORY_DIFF_FIELDS,
                    before=_cat_to_dict(before_c),
                    after={},
                    reason=f"Removed category {cid} from {to_snapshot.version_tag}.",
                )
            )
        elif before_c is not None and after_c is not None:
            b_dict = _cat_to_dict(before_c)
            a_dict = _cat_to_dict(after_c)
            changed = tuple(f for f in _CATEGORY_DIFF_FIELDS if b_dict[f] != a_dict[f])
            if changed:
                entries.append(
                    PolicyDiffEntry(
                        category_id=cid,
                        change_type="MODIFIED",
                        changed_fields=changed,
                        before={f: b_dict[f] for f in changed},
                        after={f: a_dict[f] for f in changed},
                        reason=f"Modified {', '.join(changed)} on {cid}.",
                    )
                )

    # Compare local taluka rules by (category_id, taluka_lower)
    all_lr_keys = sorted(set(from_snapshot.local_rules) | set(to_snapshot.local_rules))
    for cid, taluka_lower in all_lr_keys:
        before_lr = from_snapshot.local_rules.get((cid, taluka_lower))
        after_lr = to_snapshot.local_rules.get((cid, taluka_lower))
        display_taluka = (
            after_lr.taluka if after_lr is not None else before_lr.taluka  # type: ignore[union-attr]
        )
        if before_lr is None and after_lr is not None:
            entries.append(
                PolicyDiffEntry(
                    category_id=cid,
                    taluka_name=display_taluka,
                    change_type="ADDED",
                    changed_fields=_LOCAL_RULE_DIFF_FIELDS,
                    before={},
                    after=_lr_to_dict(after_lr),
                    reason=(
                        f"Added local rule ({cid}, {display_taluka}) -> "
                        f"{after_lr.department_id} (SLA {after_lr.sla_days}d, "
                        f"require_review={after_lr.require_review})."
                    ),
                )
            )
        elif before_lr is not None and after_lr is None:
            entries.append(
                PolicyDiffEntry(
                    category_id=cid,
                    taluka_name=display_taluka,
                    change_type="REMOVED",
                    changed_fields=_LOCAL_RULE_DIFF_FIELDS,
                    before=_lr_to_dict(before_lr),
                    after={},
                    reason=f"Removed local rule ({cid}, {display_taluka}).",
                )
            )
        elif before_lr is not None and after_lr is not None:
            b_lr = _lr_to_dict(before_lr)
            a_lr = _lr_to_dict(after_lr)
            changed = tuple(f for f in _LOCAL_RULE_DIFF_FIELDS if b_lr[f] != a_lr[f])
            if changed:
                entries.append(
                    PolicyDiffEntry(
                        category_id=cid,
                        taluka_name=display_taluka,
                        change_type="MODIFIED",
                        changed_fields=changed,
                        before={f: b_lr[f] for f in changed},
                        after={f: a_lr[f] for f in changed},
                        reason=(
                            f"Modified local rule ({cid}, {display_taluka}): "
                            f"{', '.join(changed)}."
                        ),
                    )
                )

    return tuple(entries)


def simulate_policy_change(
    from_snapshot: LoadedPolicySnapshot,
    to_snapshot: LoadedPolicySnapshot,
    cases: Iterable[Mapping[str, Any]],
    *,
    demo_date: date = DEFAULT_DEMO_DATE,
    max_samples: int = 25,
) -> PolicyImpactSimulationResult:
    """Read-only deterministic dry-run simulation comparing two policy snapshots."""
    diff_entries = diff_policy_snapshots(from_snapshot, to_snapshot)

    cases_evaluated = 0
    routes_changed = 0
    deadlines_changed = 0
    review_changed = 0
    fields_changed = 0
    overdue_before = 0
    overdue_after = 0
    samples: list[dict[str, Any]] = []

    for raw in cases:
        cases_evaluated += 1
        case_ref = str(raw.get("case_ref") or raw.get("test_id") or f"case-{cases_evaluated}")
        cid = str(raw.get("category_id") or "")
        taluka = raw.get("taluka_name") or raw.get("taluka")
        sub_raw = raw.get("submitted_date") or raw.get("submitted_on")
        if isinstance(sub_raw, datetime):
            sub_date: date | None = sub_raw.date()
        elif isinstance(sub_raw, date):
            sub_date = sub_raw
        elif isinstance(sub_raw, str) and sub_raw.strip():
            sub_date = date.fromisoformat(sub_raw.strip()[:10])
        else:
            sub_date = None

        ans_raw = raw.get("answers")
        if ans_raw is None and isinstance(raw.get("answers_json"), str):
            ans_str = raw["answers_json"].strip()
            ans_raw = json.loads(ans_str) if ans_str else {}
        answers = ans_raw if isinstance(ans_raw, dict) else {}

        before = evaluate_effective_policy(
            from_snapshot,
            category_id=cid,
            taluka_name=str(taluka) if taluka is not None else None,
            submitted_date=sub_date,
            answers=answers,
        )
        after = evaluate_effective_policy(
            to_snapshot,
            category_id=cid,
            taluka_name=str(taluka) if taluka is not None else None,
            submitted_date=sub_date,
            answers=answers,
        )

        reasons: list[str] = []
        if before.responsible_department_id != after.responsible_department_id:
            routes_changed += 1
            reasons.append("ROUTE_CHANGED")
        if before.due_date != after.due_date or before.sla_days != after.sla_days:
            deadlines_changed += 1
            reasons.append("DEADLINE_CHANGED")
        if (
            before.requires_human_review != after.requires_human_review
            or before.auto_resolution_allowed != after.auto_resolution_allowed
        ):
            review_changed += 1
            reasons.append("REVIEW_POLICY_CHANGED")
        if before.required_fields != after.required_fields:
            fields_changed += 1
            reasons.append("REQUIRED_FIELDS_CHANGED")

        if before.due_date is not None and before.due_date < demo_date:
            overdue_before += 1
        if after.due_date is not None and after.due_date < demo_date:
            overdue_after += 1

        if reasons and len(samples) < max_samples:
            samples.append(
                {
                    "case_ref": case_ref,
                    "category_id": cid,
                    "taluka_name": str(taluka or ""),
                    "submitted_date": sub_date.isoformat() if sub_date else None,
                    "reasons": reasons,
                    "before_department": before.responsible_department_id,
                    "after_department": after.responsible_department_id,
                    "before_sla_days": before.sla_days,
                    "after_sla_days": after.sla_days,
                    "before_due_date": before.due_date.isoformat() if before.due_date else None,
                    "after_due_date": after.due_date.isoformat() if after.due_date else None,
                    "before_review": before.requires_human_review,
                    "after_review": after.requires_human_review,
                    "before_required_fields": list(before.required_fields),
                    "after_required_fields": list(after.required_fields),
                    "missing_or_invalid_fields_after": list(after.missing_or_invalid_fields),
                    "evidence_mode_after": after.evidence_mode,
                    "escalation_hours_after": (
                        f"{after.escalation_supervisor_hours}|{after.escalation_senior_hours}"
                    ),
                }
            )

    warnings: list[str] = []
    if overdue_after > overdue_before:
        warnings.append(
            f"Overdue case count increases from {overdue_before} to {overdue_after} "
            f"as of {demo_date.isoformat()}."
        )
    if routes_changed > 0:
        warnings.append(
            f"{routes_changed} case(s) change responsible department; preserve sent receipts "
            "and original submission dates during reconciliation."
        )
    if fields_changed > 0:
        warnings.append(
            f"{fields_changed} case(s) have updated required intake fields; request missing "
            "details without dropping reports or delaying urgent review."
        )

    return PolicyImpactSimulationResult(
        from_snapshot_id=from_snapshot.snapshot_id,
        from_version=from_snapshot.version_tag,
        to_snapshot_id=to_snapshot.snapshot_id,
        to_version=to_snapshot.version_tag,
        dry_run=True,
        diff_entries=diff_entries,
        cases_evaluated=cases_evaluated,
        routes_changed=routes_changed,
        deadlines_changed=deadlines_changed,
        review_requirements_changed=review_changed,
        required_fields_changed=fields_changed,
        overdue_after_change=overdue_after,
        sample_impacts=tuple(samples),
        warnings=tuple(warnings),
    )


def load_fixture_cases_from_csv(
    csv_path: Path,
    *,
    states: tuple[str, ...] | None = ("OPEN",),
    limit: int | None = None,
) -> list[dict[str, Any]]:
    """Load read-only test fixture rows from `policy_cases.csv` for offline simulation."""
    allowed = {s.strip().upper() for s in states} if states is not None else None
    rows: list[dict[str, Any]] = []
    with csv_path.open("r", encoding="utf-8-sig", newline="") as fh:
        for row in csv.DictReader(fh):
            st = (row.get("state") or "").strip().upper()
            if allowed is not None and st not in allowed:
                continue
            rows.append(
                {
                    "case_ref": row.get("test_id") or "",
                    "state": st,
                    "submitted_on": row.get("submitted_on") or "",
                    "category_id": row.get("category_id") or "",
                    "taluka": row.get("taluka") or "",
                    "answers_json": row.get("answers_json") or "{}",
                }
            )
            if limit is not None and len(rows) >= limit:
                break
    return rows


def load_open_cases_readonly(conn: Any, *, limit: int = 500) -> list[dict[str, Any]]:
    """Read-only fetch of open non-terminal grievances for dry-run impact simulation."""
    rows = conn.execute(
        """
        SELECT
            g.tracking_ref,
            g.category_id,
            COALESCE(g.broad_taluka, j.name, '') AS taluka_name,
            g.created_at::date AS submitted_date,
            COALESCE(g.policy_answers, '{}'::jsonb) AS policy_answers
        FROM app.grievances g
        LEFT JOIN app.jurisdictions j ON j.id = g.jurisdiction_id
        WHERE g.status NOT IN ('RESOLVED', 'CLOSED')
        ORDER BY g.created_at ASC
        LIMIT %s;
        """,
        (limit,),
    ).fetchall()
    return [
        {
            "case_ref": str(r[0]),
            "category_id": str(r[1]),
            "taluka_name": str(r[2]),
            "submitted_date": r[3],
            "answers": dict(r[4]) if isinstance(r[4], dict) else {},
        }
        for r in rows
    ]
