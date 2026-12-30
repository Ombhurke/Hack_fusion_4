"""Canonical HackFusion V4 automation-tier, intake-field, escalation & post-reply decision helpers.

Grounded directly in `HackFusion_Policy_Updates.zip` (`V4/grievance_category_master.csv`,
`V4/local_rules.csv`, `V4/fields.csv`, `README.txt`):
- Local rules override ONLY department, SLA days, and `require_review=True`.
  `require_review=False` NEVER removes master `sensitive`, `identity_hiding`, `CRITICAL`,
  or `auto_resolution_allowed=False` protections.
- `escalation_hours` (`supervisor|senior`, earlier default `24|12`) is a post-trigger
  timer started on dispute or missed deadline — NEVER pre-breach and never resets case age.
- Silence, contractor claims alone, unverified proof, or Tier 2/3 cases NEVER auto-close.
"""

from __future__ import annotations

import json
from dataclasses import dataclass, field
from datetime import UTC, datetime, timedelta
from typing import Any, Literal

AutomationTier = Literal[
    "TIER_1_AUTONOMOUS",
    "TIER_2_ASSISTED",
    "TIER_3_PROTECTED",
]

PostReplyAction = Literal[
    "KEEP_WAITING",
    "REQUEST_CITIZEN_CONFIRMATION",
    "OFFICER_REVIEW_REQUIRED",
    "AUTO_CLOSE_ELIGIBLE",
]


@dataclass(frozen=True)
class AutomationTierDecision:
    tier: AutomationTier
    auto_dispatch_allowed: bool
    auto_close_allowed: bool
    mask_identity: bool
    route_cursor: str
    reasons: tuple[str, ...] = ()


@dataclass(frozen=True)
class IntakeFieldValidationResult:
    valid: bool
    missing_fields: tuple[str, ...] = ()
    invalid_fields: dict[str, str] = field(default_factory=dict)
    normalized_answers: dict[str, Any] = field(default_factory=dict)


@dataclass(frozen=True)
class PostTriggerEscalationState:
    level: Literal["SUPERVISOR", "SENIOR", "HUMAN_INTERVENTION"]
    hours_allowed: int
    escalated_due_at: datetime
    preserve_original_sla: bool = True


@dataclass(frozen=True)
class PostReplyDecision:
    next_action: PostReplyAction
    can_auto_close: bool
    reason_code: str


def classify_automation_tier(
    *,
    priority: str | None = None,
    category_priority: str | None = None,
    is_sensitive: bool = False,
    category_sensitive: bool = False,
    identity_hiding: bool = False,
    category_identity_hiding: bool = False,
    auto_resolution_allowed: bool = False,
    local_require_review: bool = False,
) -> AutomationTierDecision:
    """Classify a grievance into Tier 1 (autonomous), Tier 2 (assisted), or Tier 3 (protected)."""
    eff_prio = (priority or "").strip().upper()
    cat_prio = (category_priority or "").strip().upper()
    prot_reasons: list[str] = []

    if is_sensitive or category_sensitive:
        prot_reasons.append("SENSITIVE_CATEGORY")
    if identity_hiding or category_identity_hiding:
        prot_reasons.append("IDENTITY_HIDING_REQUIRED")
    if eff_prio == "CRITICAL" or cat_prio == "CRITICAL":
        prot_reasons.append("CRITICAL_PRIORITY")

    if prot_reasons:
        return AutomationTierDecision(
            tier="TIER_3_PROTECTED",
            auto_dispatch_allowed=False,
            auto_close_allowed=False,
            mask_identity=bool(identity_hiding or category_identity_hiding or is_sensitive or category_sensitive),
            route_cursor="a03:IMMEDIATE_HUMAN_QUEUE",
            reasons=tuple(prot_reasons),
        )

    review_reasons: list[str] = []
    if not auto_resolution_allowed:
        review_reasons.append("AUTO_RESOLUTION_DISABLED_BY_POLICY")
    if local_require_review:
        review_reasons.append("LOCAL_TALUKA_RULE_REQUIRES_REVIEW")

    if review_reasons:
        return AutomationTierDecision(
            tier="TIER_2_ASSISTED",
            auto_dispatch_allowed=False,
            auto_close_allowed=False,
            mask_identity=False,
            route_cursor="a06:AWAITING_OFFICER_APPROVAL",
            reasons=tuple(review_reasons),
        )

    return AutomationTierDecision(
        tier="TIER_1_AUTONOMOUS",
        auto_dispatch_allowed=True,
        auto_close_allowed=True,
        mask_identity=False,
        route_cursor="a05:AUTONOMOUS_EXECUTION",
        reasons=("POLICY_ELIGIBLE_ROUTINE_CASE",),
    )


def _parse_int_range(constraint: str | None) -> tuple[int, int] | None:
    if not constraint or ".." not in constraint:
        return None
    left, _, right = constraint.strip().partition("..")
    try:
        lo, hi = int(left.strip()), int(right.strip())
    except ValueError:
        return None
    return (lo, hi) if lo <= hi else None


def validate_v4_intake_answers(
    *,
    required_fields: list[str] | tuple[str, ...] | str,
    field_defs: dict[str, dict[str, Any]],
    answers_json: dict[str, Any] | str | None,
) -> IntakeFieldValidationResult:
    """Validate grievance answers strictly against active `V4/fields.csv` constraints.

    Missing or invalid fields return a structured follow-up list without dropping the
    report or delaying urgent review.
    """
    req_list: list[str]
    if isinstance(required_fields, str):
        req_list = [x.strip() for x in required_fields.split("|") if x.strip()]
    else:
        req_list = [str(x).strip() for x in required_fields if str(x).strip()]

    answers: dict[str, Any] = {}
    if isinstance(answers_json, str) and answers_json.strip():
        try:
            parsed = json.loads(answers_json)
            if isinstance(parsed, dict):
                answers = parsed
            else:
                return IntakeFieldValidationResult(
                    valid=False,
                    missing_fields=tuple(req_list),
                    invalid_fields={"__root__": "answers_json must be a JSON object"},
                )
        except ValueError:
            return IntakeFieldValidationResult(
                valid=False,
                missing_fields=tuple(req_list),
                invalid_fields={"__root__": "answers_json is not valid JSON"},
            )
    elif isinstance(answers_json, dict):
        answers = answers_json

    missing: list[str] = []
    invalid: dict[str, str] = {}
    normalized: dict[str, Any] = {}

    for fid in req_list:
        defn = field_defs.get(fid)
        if defn is None:
            invalid[fid] = "UNKNOWN_FIELD_DEFINITION"
            continue
        if fid not in answers or answers[fid] is None:
            missing.append(fid)
            continue

        val = answers[fid]
        ftype = str(defn.get("type") or "").strip().lower()
        constraint = str(defn.get("constraint") or "").strip()

        if ftype == "text":
            if not isinstance(val, str) or not val.strip():
                invalid[fid] = "EMPTY_OR_NON_TEXT"
            else:
                normalized[fid] = val.strip()
        elif ftype == "integer":
            if isinstance(val, bool) or not isinstance(val, int):
                invalid[fid] = "MUST_BE_WHOLE_NUMBER"
            else:
                rng = _parse_int_range(constraint)
                if rng is not None and not (rng[0] <= val <= rng[1]):
                    invalid[fid] = f"OUT_OF_RANGE_{rng[0]}_TO_{rng[1]}"
                else:
                    normalized[fid] = val
        elif ftype == "boolean":
            if not isinstance(val, bool):
                invalid[fid] = "MUST_BE_BOOLEAN"
            else:
                normalized[fid] = val
        elif ftype == "enum":
            choices = {c.strip() for c in constraint.split("|") if c.strip()}
            if not isinstance(val, str) or val.strip() not in choices:
                invalid[fid] = f"INVALID_CHOICE_EXPECTED_{'|'.join(sorted(choices))}"
            else:
                normalized[fid] = val.strip()
        else:
            invalid[fid] = f"UNSUPPORTED_FIELD_TYPE_{ftype}"

    return IntakeFieldValidationResult(
        valid=(not missing and not invalid),
        missing_fields=tuple(missing),
        invalid_fields=invalid,
        normalized_answers=normalized,
    )


def compute_post_trigger_escalation(
    *,
    triggered_at: datetime,
    current_level: int = 0,
    supervisor_hours: int | None = None,
    senior_hours: int | None = None,
) -> PostTriggerEscalationState:
    """Advance exactly one escalation level after a dispute or missed deadline.

    Defaults to `24|12` (V2/V3 README fallback) when `V4` values are missing.
    """
    sup_h = int(supervisor_hours) if (supervisor_hours and supervisor_hours > 0) else 24
    sen_h = int(senior_hours) if (senior_hours and senior_hours > 0) else 12
    base = triggered_at if triggered_at.tzinfo else triggered_at.replace(tzinfo=UTC)

    if current_level <= 0:
        return PostTriggerEscalationState(
            level="SUPERVISOR",
            hours_allowed=sup_h,
            escalated_due_at=base + timedelta(hours=sup_h),
        )
    if current_level == 1:
        return PostTriggerEscalationState(
            level="SENIOR",
            hours_allowed=sen_h,
            escalated_due_at=base + timedelta(hours=sen_h),
        )
    return PostTriggerEscalationState(
        level="HUMAN_INTERVENTION",
        hours_allowed=0,
        escalated_due_at=base,
    )


def evaluate_post_reply_closure_step(
    *,
    reply_kind: str,
    tier: AutomationTierDecision,
    evidence_mode: str = "photo_required",
    transport_accepted: bool = True,
    claimed_completion: bool = False,
    file_valid: bool = False,
    officer_note_verified: bool = False,
    evidence_relevant: bool = False,
    evidence_adequate: bool = False,
    independently_verified: bool = False,
    evidence_is_stale_or_edited: bool = False,
    citizen_recommendation: str = "none",
    contradiction_or_injection: bool = False,
) -> PostReplyDecision:
    """Route a correlated contractor reply deterministically without unsafe auto-closure."""
    if contradiction_or_injection:
        return PostReplyDecision("OFFICER_REVIEW_REQUIRED", False, "CONTRADICTION_OR_MALICIOUS_REPLY")

    kind = (reply_kind or "").strip().lower()
    if kind in {"acknowledgement", "eta_update", "partial_progress", "inspection_scheduled"} and not claimed_completion:
        return PostReplyDecision("KEEP_WAITING", False, "WORK_NOT_YET_COMPLETED")

    if not claimed_completion:
        return PostReplyDecision("KEEP_WAITING", False, "NO_COMPLETION_CLAIM")

    if tier.tier != "TIER_1_AUTONOMOUS":
        return PostReplyDecision("OFFICER_REVIEW_REQUIRED", False, f"{tier.tier}_REQUIRES_OFFICER_CLOSURE")

    from app.features.v4_investigation.autonomous_execution import (
        evaluate_autonomous_closure_decision,
    )

    proof_ready = (
        (str(evidence_mode or "").lower() == "officer_note" and officer_note_verified)
        or (file_valid and evidence_relevant and evidence_adequate and independently_verified and not evidence_is_stale_or_edited)
    )
    if not proof_ready:
        return PostReplyDecision("OFFICER_REVIEW_REQUIRED", False, "INSUFFICIENT_OR_UNVERIFIED_PROOF")

    rec = (citizen_recommendation or "none").strip().lower()
    if rec in {"none", "pending", "silence", ""}:
        return PostReplyDecision("REQUEST_CITIZEN_CONFIRMATION", False, "AWAITING_EXPLICIT_CITIZEN_YES_NO")

    # Normalize unambiguous explicit confirmation tokens onto evaluate_proof_gate's contract.
    # Words like "ok" / "done" / "thanks" / "unsure" NEVER count as confirmation.
    canonical_rec = (
        "ALL_YES_RECOMMEND_REVIEW"
        if rec in {"all_yes_recommend_review", "resolved", "yes"}
        else rec.upper()
    )
    can_close, reason = evaluate_autonomous_closure_decision(
        priority="MEDIUM",
        is_sensitive=False,
        identity_hiding=False,
        local_require_review=False,
        policy_auto_resolution_allowed=tier.auto_close_allowed,
        evidence_mode=evidence_mode,
        transport_accepted=transport_accepted,
        claimed_completion=claimed_completion,
        file_valid=file_valid,
        officer_note_verified=officer_note_verified,
        evidence_relevant=evidence_relevant,
        evidence_adequate=evidence_adequate,
        independently_verified=independently_verified,
        evidence_is_stale_or_edited=evidence_is_stale_or_edited,
        citizen_recommendation=canonical_rec,
    )
    if can_close:
        return PostReplyDecision("AUTO_CLOSE_ELIGIBLE", True, reason)
    return PostReplyDecision("OFFICER_REVIEW_REQUIRED", False, reason)
