"""Pure ordered R00-R10 & R99 decision rule evaluator per Playbook page 26."""

from __future__ import annotations

from datetime import datetime

from ._contracts_bridge import (
    C5DecisionPacket,
    ContractRejectionError,
    DecisionRuleId,
    compute_c5_packet_digest,
    verify_c5_review_against_packet,
)
from .schemas import DecisionBlockerDetail, DecisionEvaluationInput, DecisionPreviewResult

_RULE_PRIORITY: dict[DecisionRuleId, int] = {
    "R00": 0,
    "R01": 1,
    "R02": 2,
    "R03": 3,
    "R04": 4,
    "R05": 5,
    "R06": 6,
    "R07": 7,
    "R08": 8,
    "R09": 9,
    "R10": 10,
    "R99": 99,
}


def evaluate_decision_rules(
    inp: DecisionEvaluationInput,
    *,
    now: datetime,
) -> DecisionPreviewResult:
    """Evaluate R00-R10 & R99 strictly in priority order while collecting all blockers."""
    blockers: list[DecisionBlockerDetail] = []

    # R00 Scope: wrong scope, obsolete epoch, revoked/changed authority, unsupported category
    scope_wrong = (
        inp.expected_department_id is not None and inp.department_id != inp.expected_department_id
    )
    if (
        inp.expected_epoch != inp.current_epoch
        or not inp.authority_valid
        or not inp.policy_version_active
        or scope_wrong
    ):
        blockers.append(
            DecisionBlockerDetail(
                rule_id="R00",
                blocker_code="SCOPE_EPOCH_OR_AUTHORITY_STALE",
                explanation=(
                    "Case scope, epoch, policy version, or approval authority changed "
                    "since packet creation."
                ),
                required_fact=f"epoch={inp.current_epoch} dept={inp.department_id}",
                way_out=(
                    "Refresh decision packet under current epoch and authority; "
                    "do not retry stale write."
                ),
            )
        )

    if not inp.category_supported:
        blockers.append(
            DecisionBlockerDetail(
                rule_id="R99",
                blocker_code="UNSUPPORTED_CATEGORY_OR_COMBINATION",
                explanation="Unsupported category or state combination held for human reviewer.",
                required_fact="valid_category_master_entry",
                way_out="Officer or admin maps category cleanly or assigns manual review.",
            )
        )

    # R01 Risk: urgent, sensitive, or identity-hiding work requires authorized manual path
    if (
        inp.is_urgent or inp.is_sensitive or inp.identity_hiding
    ) and not inp.manual_risk_path_authorized:
        blockers.append(
            DecisionBlockerDetail(
                rule_id="R01",
                blocker_code="RISK_HUMAN_QUEUE_REQUIRED",
                explanation=(
                    "Urgent, sensitive, or identity-protected cases cannot auto-resolve and must "
                    "proceed via an authorized manual human path."
                ),
                required_fact=(
                    f"urgent={inp.is_urgent}, sensitive={inp.is_sensitive}, "
                    f"id_hidden={inp.identity_hiding}"
                ),
                way_out=(
                    "Route to authorized human reviewer and record manual risk-path authorization."
                ),
            )
        )

    # R02 Owner: missing owner or missing mandatory task owner
    if not inp.owner_id or inp.owner_id.startswith("UNASSIGNED"):
        blockers.append(
            DecisionBlockerDetail(
                rule_id="R02",
                blocker_code="MISSING_ACCOUNTABLE_OWNER",
                explanation="No accountable current officer or mandatory task owner assigned.",
                required_fact="owner_id",
                way_out="Assign an eligible active officer/owner to clear hold.",
            )
        )

    # R03 Proof & mandatory work: physical cases need C3 proof + completed mandatory tasks
    if inp.is_physical_work:
        if inp.mandatory_tasks is not None and not inp.mandatory_tasks.all_mandatory_completed:
            blockers.append(
                DecisionBlockerDetail(
                    rule_id="R03",
                    blocker_code="MANDATORY_TASKS_INCOMPLETE",
                    explanation=(
                        f"Mandatory field tasks remain unfinished: "
                        f"{inp.mandatory_tasks.incomplete_mandatory_task_ids}."
                    ),
                    required_fact="all_mandatory_tasks_completed",
                    way_out="Complete and verify every prerequisite field work task.",
                )
            )
        if inp.c3_proof is None or inp.c3_proof.verdict != "sufficient":
            verdict = inp.c3_proof.verdict if inp.c3_proof else "missing"
            blockers.append(
                DecisionBlockerDetail(
                    rule_id="R03",
                    blocker_code=f"PROOF_NOT_SUFFICIENT:{verdict.upper()}",
                    explanation=(
                        f"Required proof verdict is '{verdict}'; physical resolution "
                        "requires 'sufficient'."
                    ),
                    required_fact="c3_proof.verdict == sufficient",
                    way_out="Collect sufficient verified proof or complete site inspection.",
                )
            )

    # R04 Dissent: localized dissent / unresolved / partial claims keep case open
    c4 = inp.c4_consultation
    if c4 is not None and (c4.partial_count > 0 or c4.denied_count > 0):
        blockers.append(
            DecisionBlockerDetail(
                rule_id="R04",
                blocker_code="LOCALIZED_DISSENT_OR_PARTIAL_FAILURE",
                explanation=(
                    f"Consultation recorded partial={c4.partial_count}, denied={c4.denied_count} "
                    f"(segments={c4.unresolved_segments}); case remains open."
                ),
                required_fact="resolved_dissent_or_rework",
                way_out="Retain original statement and remediate affected branch before closing.",
            )
        )

    # R05 Waiting: active consultation window still open before cutoff
    if (
        inp.consultation_active
        and inp.consultation_due_at is not None
        and now < inp.consultation_due_at
        and not inp.early_exit_permitted
    ):
        blockers.append(
            DecisionBlockerDetail(
                rule_id="R05",
                blocker_code="CONSULTATION_WINDOW_OPEN",
                explanation=(
                    "Seven-day consultation window active until "
                    f"{inp.consultation_due_at.isoformat()}."
                ),
                required_fact=f"now >= {inp.consultation_due_at.isoformat()}",
                way_out=(
                    "Await consultation deadline or record permitted unanimous early completion."
                ),
            )
        )

    # R07 Silence: timed-out or unreachable response vs valid scoped R07 exception
    # X23: sole silent reporter or zero responses NEVER infers agreement!
    if c4 is not None:
        all_silent_or_timed_out = (
            c4.eligible_cohort_count > 0
            and (c4.timed_out_count > 0 or c4.responded_count == 0 or c4.unreachable_count > 0)
            and c4.confirmed_count == 0
        )
        partial_silence = c4.timed_out_count > 0 or c4.unreachable_count > 0
        if all_silent_or_timed_out or partial_silence:
            exc = inp.r07_exception
            exc_valid = exc is not None and exc.evidence_version == c4.evidence_version
            if not exc_valid:
                detail = (
                    "Sole reporter or cohort remained silent / unreachable; agreement cannot be "
                    "inferred (X23)."
                    if all_silent_or_timed_out
                    else f"Silence/unreachable recorded (timed_out={c4.timed_out_count}, "
                    f"unreachable={c4.unreachable_count}) without scoped R07 exception."
                )
                if exc is not None and exc.evidence_version != c4.evidence_version:
                    detail = (
                        f"Existing R07 exception bound to evidence v{exc.evidence_version} "
                        f"is stale against current v{c4.evidence_version} (X30)."
                    )
                blockers.append(
                    DecisionBlockerDetail(
                        rule_id="R07",
                        blocker_code="SILENCE_OR_UNREACHABLE_REQUIRES_R07_REVIEW",
                        explanation=detail,
                        required_fact=f"r07_exception.evidence_version == {c4.evidence_version}",
                        way_out="Approve scoped no-response review retaining historical timeout.",
                    )
                )

    # Evaluate controlling rule from active blockers vs eligible completion paths
    blockers.sort(key=lambda b: _RULE_PRIORITY[b.rule_id])
    evidence_refs = [r.evidence_id for r in inp.c3_proof.evidence_refs] if inp.c3_proof else []

    # Provisional controlling rule before R06 review check
    preliminary_rule: DecisionRuleId = (
        blockers[0].rule_id
        if blockers
        else (
            "R08"
            if (
                not inp.is_physical_work
                and inp.auto_resolution_allowed
                and not inp.is_sensitive
                and not inp.identity_hiding
                and inp.model_confidence is not None
                and inp.model_confidence >= inp.confidence_threshold
            )
            else ("R09" if inp.is_physical_work else "R10")
        )
    )

    preliminary_blocker_codes = [b.blocker_code for b in blockers]
    provisional_digest = compute_c5_packet_digest(
        packet_id=inp.packet_id,
        version=inp.packet_version,
        case_id=inp.case_id,
        epoch=inp.current_epoch,
        rule_id=preliminary_rule,
        blockers=preliminary_blocker_codes,
    )
    provisional_packet = C5DecisionPacket(
        packet_id=inp.packet_id,
        version=inp.packet_version,
        case_id=inp.case_id,
        epoch=inp.current_epoch,
        rule_id=preliminary_rule,
        blockers=preliminary_blocker_codes,
        allowed_actions=["approve", "request_correction", "hold"],
        digest=provisional_digest,
        requires_independent_review=inp.requires_independent_review,
    )

    # R06 Review: if independent review required, verify receipt matches exact current packet/digest
    if inp.requires_independent_review:
        if inp.c5_review_receipt is None:
            blockers.append(
                DecisionBlockerDetail(
                    rule_id="R06",
                    blocker_code="INDEPENDENT_REVIEW_MISSING",
                    explanation="Independent B07 review receipt is required before advancing.",
                    required_fact=f"c5_review matching {provisional_digest[:12]}",
                    way_out="Obtain independent review decision bound to current packet digest.",
                )
            )
        else:
            try:
                verify_c5_review_against_packet(
                    provisional_packet,
                    inp.c5_review_receipt,
                    now=now,
                    prior_owner_ids=set(inp.prior_owner_ids),
                )
                if inp.c5_review_receipt.decision != "accept":
                    blockers.append(
                        DecisionBlockerDetail(
                            rule_id="R06",
                            blocker_code=f"REVIEW_HELD:{inp.c5_review_receipt.decision.upper()}",
                            explanation=(
                                f"Independent reviewer chose '{inp.c5_review_receipt.decision}': "
                                f"{inp.c5_review_receipt.rationale}"
                            ),
                            required_fact="reviewer_decision == accept",
                            way_out="Address reviewer correction or inspection request.",
                        )
                    )
            except ContractRejectionError as exc:
                blockers.append(
                    DecisionBlockerDetail(
                        rule_id="R06",
                        blocker_code=f"REVIEW_{exc.code}",
                        explanation=exc.message,
                        required_fact="valid_unexpired_unconflicted_c5_review",
                        way_out="Refresh packet and obtain new non-conflicted independent review.",
                    )
                )

    blockers.sort(key=lambda b: _RULE_PRIORITY[b.rule_id])
    can_auto_digital = (
        len(blockers) == 0
        and not inp.is_physical_work
        and inp.auto_resolution_allowed
        and not inp.is_sensitive
        and not inp.identity_hiding
        and inp.model_confidence is not None
        and inp.model_confidence >= inp.confidence_threshold
    )
    can_commit_physical = len(blockers) == 0 and inp.is_physical_work

    if blockers:
        controlling_rule: DecisionRuleId = blockers[0].rule_id
        recommended_status = (
            "REJECTED_STALE"
            if controlling_rule == "R00"
            else ("NEEDS_REVIEW" if controlling_rule in {"R01", "R06", "R99"} else "HELD")
        )
    elif can_auto_digital:
        controlling_rule = "R08"
        recommended_status = "RESOLVED"
    elif can_commit_physical:
        controlling_rule = "R09"
        recommended_status = "RESOLVED"
    else:
        controlling_rule = "R10"
        recommended_status = "NEEDS_REVIEW"

    awaiting_initial_b07 = (
        len(blockers) == 1 and blockers[0].blocker_code == "INDEPENDENT_REVIEW_MISSING"
    )
    if awaiting_initial_b07:
        final_packet = provisional_packet
    else:
        final_codes = [b.blocker_code for b in blockers]
        final_digest = compute_c5_packet_digest(
            packet_id=inp.packet_id,
            version=inp.packet_version,
            case_id=inp.case_id,
            epoch=inp.current_epoch,
            rule_id=controlling_rule,
            blockers=final_codes,
        )
        final_packet = C5DecisionPacket(
            packet_id=inp.packet_id,
            version=inp.packet_version,
            case_id=inp.case_id,
            epoch=inp.current_epoch,
            rule_id=controlling_rule,
            blockers=final_codes,
            allowed_actions=(
                ["commit_digital_ai"]
                if can_auto_digital
                else (
                    ["commit_physical_human"] if can_commit_physical else ["hold", "request_review"]
                )
            ),
            digest=final_digest,
            requires_independent_review=inp.requires_independent_review,
        )

    return DecisionPreviewResult(
        case_id=inp.case_id,
        epoch=inp.current_epoch,
        controlling_rule_id=controlling_rule,
        recommended_status=recommended_status,  # type: ignore[arg-type]
        can_auto_resolve_digital=can_auto_digital,
        can_commit_physical=can_commit_physical,
        blockers=blockers,
        required_facts={
            "is_physical_work": inp.is_physical_work,
            "is_sensitive": inp.is_sensitive,
            "identity_hiding": inp.identity_hiding,
            "c3_verdict": inp.c3_proof.verdict if inp.c3_proof else None,
            "c4_evidence_version": c4.evidence_version if c4 else None,
        },
        evidence_refs=evidence_refs,
        c5_packet=final_packet,
    )
