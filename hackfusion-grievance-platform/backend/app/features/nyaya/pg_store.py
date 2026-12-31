"""Durable PostgreSQL repository helpers for all 6 LokSuno Nyaya runtime services.

Uses `open_backend_service_transaction()` with least-privilege `loksuno_service_worker`.
All operations are strictly parameterized, transactional, and fail-closed (never silently
fall back to in-memory storage when the database is unavailable).
"""

from __future__ import annotations

import json
import uuid
from typing import Any

from app.core.database import open_backend_service_transaction


# ---------------------------------------------------------------------------
# Module 1: Protected cases, history, and durable review queue
# ---------------------------------------------------------------------------
def pg_save_protected_case(record: Any, queue_entry: Any) -> None:
    with open_backend_service_transaction() as conn:
        with conn.cursor() as cur:
            cur.execute(
                """
                INSERT INTO app.nyaya_protected_cases (
                    id, tracking_ref, citizen_user_id, routing_track, automation_tier,
                    concern_labels, safety_level, urgent_escalation_required,
                    lifecycle_state, requires_confidential_review, preferred_language,
                    classifier_source, classifier_model_id, policy_reasons,
                    redacted_summary, confidential_storage_key, idempotency_key,
                    created_at, updated_at
                ) VALUES (
                    %s, %s, %s, %s, 'TIER_3_PROTECTED',
                    %s::jsonb, %s, %s,
                    %s, true, %s,
                    %s, %s, %s::jsonb,
                    %s, %s, %s,
                    %s, %s
                )
                ON CONFLICT (id) DO NOTHING
                """,
                (
                    record.case_id,
                    record.tracking_ref,
                    record.citizen_user_id,
                    record.routing_track,
                    json.dumps(list(record.concern_labels)),
                    record.safety_level,
                    record.urgent_escalation_required,
                    record.lifecycle_state,
                    record.preferred_language,
                    record.classifier_source,
                    record.classifier_model_id,
                    json.dumps(list(record.policy_reasons)),
                    record.redacted_summary,
                    record.confidential_payload_enc_ref,
                    record.idempotency_key,
                    record.created_at,
                    record.updated_at,
                ),
            )
            for evt in record.status_history:
                cur.execute(
                    """
                    INSERT INTO app.nyaya_case_status_history (
                        id, protected_case_id, from_state, to_state,
                        actor_kind, reason_code, redacted_note, created_at
                    ) VALUES (%s, %s, %s, %s, %s, %s, %s, %s)
                    ON CONFLICT (id) DO NOTHING
                    """,
                    (
                        evt.event_id,
                        record.case_id,
                        evt.from_state,
                        evt.to_state,
                        evt.actor_kind,
                        evt.reason_code,
                        evt.redacted_note,
                        evt.created_at,
                    ),
                )
            cur.execute(
                """
                INSERT INTO app.nyaya_protected_review_queue (
                    id, protected_case_id, queue_status, priority_rank,
                    urgent_flag, routing_track, concern_labels, created_at, updated_at
                ) VALUES (%s, %s, %s, %s, %s, %s, %s::jsonb, %s, %s)
                ON CONFLICT (protected_case_id) DO NOTHING
                """,
                (
                    queue_entry.queue_id,
                    queue_entry.protected_case_id,
                    queue_entry.queue_status,
                    queue_entry.priority_rank,
                    queue_entry.urgent_flag,
                    queue_entry.routing_track,
                    json.dumps(list(queue_entry.concern_labels)),
                    queue_entry.created_at,
                    queue_entry.created_at,
                ),
            )


def pg_load_protected_cases() -> list[dict[str, Any]]:
    with open_backend_service_transaction() as conn:
        with conn.cursor() as cur:
            cur.execute(
                """
                SELECT id, tracking_ref, citizen_user_id, routing_track, concern_labels,
                       safety_level, urgent_escalation_required, lifecycle_state,
                       preferred_language, classifier_source, classifier_model_id,
                       policy_reasons, redacted_summary, confidential_storage_key,
                       idempotency_key, created_at, updated_at
                FROM app.nyaya_protected_cases
                ORDER BY created_at ASC
                """
            )
            cases = cur.fetchall()
            cur.execute(
                """
                SELECT id, protected_case_id, from_state, to_state,
                       actor_kind, reason_code, redacted_note, created_at
                FROM app.nyaya_case_status_history
                ORDER BY created_at ASC
                """
            )
            hist_rows = cur.fetchall()

    hist_by_case: dict[uuid.UUID, list[dict[str, Any]]] = {}
    for h in hist_rows:
        hist_by_case.setdefault(h[1], []).append(
            {
                "event_id": h[0],
                "from_state": h[2],
                "to_state": h[3],
                "actor_kind": h[4],
                "reason_code": h[5],
                "redacted_note": h[6],
                "created_at": h[7],
            }
        )
    return [
        {
            "case_id": r[0],
            "tracking_ref": r[1],
            "citizen_user_id": r[2],
            "routing_track": r[3],
            "concern_labels": list(r[4] or []),
            "safety_level": r[5],
            "urgent_escalation_required": bool(r[6]),
            "lifecycle_state": r[7],
            "preferred_language": r[8],
            "classifier_source": r[9],
            "classifier_model_id": r[10],
            "policy_reasons": list(r[11] or []),
            "redacted_summary": r[12],
            "confidential_payload_enc_ref": r[13] or "",
            "idempotency_key": r[14],
            "created_at": r[15],
            "updated_at": r[16],
            "status_history": hist_by_case.get(r[0], []),
        }
        for r in cases
    ]


# ---------------------------------------------------------------------------
# Module 2: Officer profiles, conflicts, assignments, notes & partners
# ---------------------------------------------------------------------------
def pg_upsert_officer_profile(view: Any) -> None:
    with open_backend_service_transaction() as conn:
        with conn.cursor() as cur:
            cur.execute(
                """
                INSERT INTO app.nyaya_officer_profiles (
                    id, officer_user_id, display_name, is_active,
                    can_handle_sensitive_cases, can_manage_directory,
                    jurisdiction_scope, covered_talukas, specializations,
                    availability_status, max_concurrent_cases, active_workload,
                    created_at, updated_at
                ) VALUES (
                    %s, %s, %s, %s,
                    %s, %s,
                    %s, %s::jsonb, %s::jsonb,
                    %s, %s, %s,
                    %s, %s
                )
                ON CONFLICT (officer_user_id) DO UPDATE SET
                    display_name = EXCLUDED.display_name,
                    is_active = EXCLUDED.is_active,
                    can_handle_sensitive_cases = EXCLUDED.can_handle_sensitive_cases,
                    can_manage_directory = EXCLUDED.can_manage_directory,
                    jurisdiction_scope = EXCLUDED.jurisdiction_scope,
                    covered_talukas = EXCLUDED.covered_talukas,
                    specializations = EXCLUDED.specializations,
                    availability_status = EXCLUDED.availability_status,
                    max_concurrent_cases = EXCLUDED.max_concurrent_cases,
                    active_workload = EXCLUDED.active_workload,
                    updated_at = EXCLUDED.updated_at
                """,
                (
                    uuid.uuid4(),
                    view.officer_user_id,
                    view.display_name,
                    view.is_active,
                    view.can_handle_sensitive_cases,
                    view.can_manage_directory,
                    view.jurisdiction_scope,
                    json.dumps(list(view.covered_talukas)),
                    json.dumps(list(view.specializations)),
                    view.availability_status,
                    view.max_concurrent_cases,
                    view.active_workload,
                    view.created_at,
                    view.updated_at,
                ),
            )


def pg_save_conflict(rec: Any) -> None:
    with open_backend_service_transaction() as conn:
        with conn.cursor() as cur:
            cur.execute(
                """
                INSERT INTO app.nyaya_case_conflicts (
                    id, protected_case_id, officer_user_id, conflict_type,
                    reason_redacted, declared_by_user_id, is_active, created_at
                ) VALUES (%s, %s, %s, %s, %s, %s, %s, %s)
                ON CONFLICT (protected_case_id, officer_user_id, conflict_type) DO NOTHING
                """,
                (
                    rec.id,
                    rec.protected_case_id,
                    rec.officer_user_id,
                    rec.conflict_type,
                    rec.reason_redacted,
                    rec.declared_by_user_id,
                    rec.is_active,
                    rec.created_at,
                ),
            )


def pg_save_assignment(assignment: Any, prev_assignment_id: uuid.UUID | None = None) -> None:
    with open_backend_service_transaction() as conn:
        with conn.cursor() as cur:
            if prev_assignment_id is not None:
                cur.execute(
                    """
                    UPDATE app.nyaya_case_assignments
                    SET assignment_status = 'REASSIGNED', released_at = NOW()
                    WHERE id = %s
                    """,
                    (prev_assignment_id,),
                )
            cur.execute(
                """
                INSERT INTO app.nyaya_case_assignments (
                    id, protected_case_id, officer_user_id, previous_officer_user_id,
                    assignment_kind, assignment_status, reason_code, case_version, created_at
                ) VALUES (%s, %s, %s, %s, %s, %s, %s, %s, %s)
                ON CONFLICT (id) DO NOTHING
                """,
                (
                    assignment.assignment_id,
                    assignment.protected_case_id,
                    assignment.officer_user_id,
                    assignment.previous_officer_user_id,
                    assignment.assignment_kind,
                    assignment.assignment_status,
                    assignment.reason_code,
                    assignment.case_version,
                    assignment.created_at,
                ),
            )


def pg_save_private_note(note: Any) -> None:
    with open_backend_service_transaction() as conn:
        with conn.cursor() as cur:
            cur.execute(
                """
                INSERT INTO app.nyaya_private_case_notes (
                    id, protected_case_id, author_officer_user_id, note_text, created_at
                ) VALUES (%s, %s, %s, %s, %s)
                ON CONFLICT (id) DO NOTHING
                """,
                (
                    note.note_id,
                    note.protected_case_id,
                    note.author_officer_user_id,
                    note.note_text,
                    note.created_at,
                ),
            )


def pg_upsert_partner(view: Any) -> None:
    with open_backend_service_transaction() as conn:
        with conn.cursor() as cur:
            cur.execute(
                """
                INSERT INTO app.nyaya_referral_partners (
                    id, partner_code, organization_name, partner_class, authority_type,
                    can_determine_legal_outcome, legal_jurisdiction, geographic_coverage,
                    complaint_types_handled, eligibility_requirements, authorized_referral_channels,
                    official_email, official_phone, escalation_contact, source_url,
                    verification_document_ref, verification_status, verified_at, expires_at,
                    is_active, data_origin, created_at, updated_at
                ) VALUES (
                    %s, %s, %s, %s, %s,
                    %s, %s, %s::jsonb,
                    %s::jsonb, %s, %s::jsonb,
                    %s, %s, %s, %s,
                    %s, %s, %s, %s,
                    %s, %s, %s, %s
                )
                ON CONFLICT (partner_code) DO UPDATE SET
                    organization_name = EXCLUDED.organization_name,
                    partner_class = EXCLUDED.partner_class,
                    authority_type = EXCLUDED.authority_type,
                    can_determine_legal_outcome = EXCLUDED.can_determine_legal_outcome,
                    legal_jurisdiction = EXCLUDED.legal_jurisdiction,
                    geographic_coverage = EXCLUDED.geographic_coverage,
                    complaint_types_handled = EXCLUDED.complaint_types_handled,
                    eligibility_requirements = EXCLUDED.eligibility_requirements,
                    authorized_referral_channels = EXCLUDED.authorized_referral_channels,
                    official_email = EXCLUDED.official_email,
                    official_phone = EXCLUDED.official_phone,
                    verification_status = EXCLUDED.verification_status,
                    verified_at = EXCLUDED.verified_at,
                    expires_at = EXCLUDED.expires_at,
                    is_active = EXCLUDED.is_active,
                    data_origin = EXCLUDED.data_origin,
                    updated_at = EXCLUDED.updated_at
                """,
                (
                    view.partner_id,
                    view.partner_code,
                    view.organization_name,
                    view.partner_class,
                    view.authority_type,
                    view.can_determine_legal_outcome,
                    view.legal_jurisdiction,
                    json.dumps(list(view.geographic_coverage)),
                    json.dumps(list(view.complaint_types_handled)),
                    view.eligibility_requirements,
                    json.dumps(list(view.authorized_referral_channels)),
                    view.official_email,
                    view.official_phone,
                    view.escalation_contact,
                    view.source_url,
                    view.verification_document_ref,
                    view.verification_status,
                    view.verified_at,
                    view.expires_at,
                    view.is_active,
                    view.data_origin,
                    view.created_at,
                    view.updated_at,
                ),
            )


# ---------------------------------------------------------------------------
# Module 3: Recommendations, decisions, and privacy-safe execution events
# ---------------------------------------------------------------------------
def pg_save_recommendation(rec: Any) -> None:
    with open_backend_service_transaction() as conn:
        with conn.cursor() as cur:
            cur.execute(
                """
                INSERT INTO app.nyaya_recommendations (
                    id, protected_case_id, tracking_ref, concern_labels,
                    recommended_partners, legal_frameworks, citations,
                    missing_information, safety_indicators, consent_requirements,
                    draft_referral_text, justification, requires_qualified_human_review,
                    approval_status, assistant_source, created_at, updated_at
                ) VALUES (
                    %s, %s, %s, %s::jsonb,
                    %s::jsonb, %s::jsonb, %s::jsonb,
                    %s::jsonb, %s::jsonb, %s::jsonb,
                    %s, %s, %s,
                    %s, %s, %s, %s
                )
                ON CONFLICT (id) DO UPDATE SET
                    approval_status = EXCLUDED.approval_status,
                    draft_referral_text = EXCLUDED.draft_referral_text,
                    updated_at = EXCLUDED.updated_at
                """,
                (
                    rec.recommendation_id,
                    rec.protected_case_id,
                    rec.tracking_ref,
                    json.dumps(list(rec.concern_labels)),
                    json.dumps([p.model_dump(mode="json") for p in rec.recommended_partners]),
                    json.dumps(list(rec.legal_frameworks)),
                    json.dumps([c.model_dump(mode="json") for c in rec.citations]),
                    json.dumps(list(rec.missing_information)),
                    json.dumps({"safety_level": rec.safety_level, "urgent": rec.urgent_escalation_required}),
                    json.dumps(list(rec.consent_requirements)),
                    rec.draft_referral_text,
                    rec.justification,
                    rec.requires_qualified_human_review,
                    rec.approval_status,
                    rec.assistant_source,
                    rec.created_at,
                    rec.updated_at,
                ),
            )


def pg_save_recommendation_decision(dec: Any) -> None:
    with open_backend_service_transaction() as conn:
        with conn.cursor() as cur:
            cur.execute(
                """
                INSERT INTO app.nyaya_recommendation_decisions (
                    id, recommendation_id, protected_case_id, officer_user_id,
                    decision, selected_partner_codes, decision_note, created_at
                ) VALUES (%s, %s, %s, %s, %s, %s::jsonb, %s, %s)
                ON CONFLICT (id) DO NOTHING
                """,
                (
                    dec.decision_id,
                    dec.recommendation_id,
                    dec.protected_case_id,
                    dec.officer_user_id,
                    dec.decision,
                    json.dumps(list(dec.selected_partner_codes)),
                    dec.decision_note,
                    dec.created_at,
                ),
            )


def pg_save_agent_event(evt: Any) -> None:
    with open_backend_service_transaction() as conn:
        with conn.cursor() as cur:
            cur.execute(
                """
                INSERT INTO app.nyaya_agent_execution_events (
                    id, protected_case_id, recommendation_id, step_name,
                    step_status, summary, metadata, created_at
                ) VALUES (%s, %s, %s, %s, %s, %s, %s::jsonb, %s)
                ON CONFLICT (id) DO NOTHING
                """,
                (
                    evt.event_id,
                    evt.protected_case_id,
                    evt.recommendation_id,
                    evt.step_name,
                    evt.step_status,
                    evt.summary,
                    json.dumps(dict(evt.metadata)),
                    evt.created_at,
                ),
            )


# ---------------------------------------------------------------------------
# Module 4: Referrals, outbox, callbacks, and deadlines
# ---------------------------------------------------------------------------
def pg_save_referral(ref: Any, idempotency_key: str) -> None:
    with open_backend_service_transaction() as conn:
        with conn.cursor() as cur:
            cur.execute(
                """
                INSERT INTO app.nyaya_referrals (
                    id, protected_case_id, recommendation_id, partner_code,
                    partner_class, approved_channel, approval_digest, assignment_id,
                    case_version, referral_state, external_reference, is_simulated,
                    permitted_disclosure_scope, redacted_citizen_status,
                    idempotency_key, created_by_officer_id, created_at, updated_at
                ) VALUES (
                    %s, %s, %s, %s,
                    %s, %s, %s, %s,
                    %s, %s, %s, %s,
                    %s::jsonb, %s,
                    %s, %s, %s, %s
                )
                ON CONFLICT (id) DO UPDATE SET
                    referral_state = EXCLUDED.referral_state,
                    external_reference = EXCLUDED.external_reference,
                    redacted_citizen_status = EXCLUDED.redacted_citizen_status,
                    updated_at = EXCLUDED.updated_at
                """,
                (
                    ref.referral_id,
                    ref.protected_case_id,
                    ref.recommendation_id,
                    ref.partner_code,
                    ref.partner_class,
                    ref.approved_channel,
                    ref.approval_digest,
                    ref.assignment_id,
                    ref.case_version,
                    ref.referral_state,
                    ref.external_reference,
                    ref.is_simulated,
                    json.dumps(list(ref.permitted_disclosure_scope)),
                    ref.redacted_citizen_status,
                    idempotency_key,
                    ref.assignment_id,  # safe placeholder if caller didn't pass officer id separately
                    ref.created_at,
                    ref.updated_at,
                ),
            )
            if ref.outbox is not None:
                cur.execute(
                    """
                    INSERT INTO app.nyaya_referral_outbox (
                        id, referral_id, partner_code, channel, dispatch_mode,
                        outbox_status, attempt_count, max_attempts, idempotency_key,
                        last_error_code, updated_at
                    ) VALUES (%s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s)
                    ON CONFLICT (id) DO UPDATE SET
                        outbox_status = EXCLUDED.outbox_status,
                        attempt_count = EXCLUDED.attempt_count,
                        updated_at = EXCLUDED.updated_at
                    """,
                    (
                        ref.outbox.outbox_id,
                        ref.outbox.referral_id,
                        ref.outbox.partner_code,
                        ref.outbox.channel,
                        ref.outbox.dispatch_mode,
                        ref.outbox.outbox_status,
                        ref.outbox.attempt_count,
                        ref.outbox.max_attempts,
                        ref.outbox.idempotency_key,
                        ref.outbox.last_error_code,
                        ref.outbox.updated_at,
                    ),
                )


def pg_save_callback_seen(event_id: str, referral_id: uuid.UUID, external_ref: str | None) -> None:
    with open_backend_service_transaction() as conn:
        with conn.cursor() as cur:
            cur.execute(
                """
                INSERT INTO app.nyaya_referral_callbacks_seen (
                    event_id, referral_id, external_reference, verified_signature
                ) VALUES (%s, %s, %s, true)
                """,
                (event_id, referral_id, external_ref),
            )


def pg_save_deadline(dl: Any) -> None:
    with open_backend_service_transaction() as conn:
        with conn.cursor() as cur:
            cur.execute(
                """
                INSERT INTO app.nyaya_referral_deadlines (
                    id, referral_id, protected_case_id, deadline_kind,
                    due_at, alert_status, dedupe_key, escalated_to_independent_review,
                    updated_at
                ) VALUES (%s, %s, %s, %s, %s, %s, %s, %s, %s)
                ON CONFLICT (dedupe_key) DO UPDATE SET
                    alert_status = EXCLUDED.alert_status,
                    escalated_to_independent_review = EXCLUDED.escalated_to_independent_review,
                    updated_at = EXCLUDED.updated_at
                """,
                (
                    dl.deadline_id,
                    dl.referral_id,
                    dl.protected_case_id,
                    dl.deadline_kind,
                    dl.due_at,
                    dl.alert_status,
                    dl.dedupe_key,
                    dl.escalated_to_independent_review,
                    dl.updated_at,
                ),
            )


# ---------------------------------------------------------------------------
# Module 5: Outcomes, citizen responses, appeals, and admin closures
# ---------------------------------------------------------------------------
def pg_save_outcome(outcome: Any) -> None:
    with open_backend_service_transaction() as conn:
        with conn.cursor() as cur:
            cur.execute(
                """
                INSERT INTO app.nyaya_official_outcomes (
                    id, protected_case_id, referral_id, partner_code,
                    external_reference, issuing_authority, outcome_status,
                    outcome_summary, restricted_evidence_ref, version,
                    superseded_by_outcome_id, verified_by_officer_id,
                    verified_at, created_at
                ) VALUES (
                    %s, %s, %s, %s,
                    %s, %s, %s,
                    %s, %s, %s,
                    %s, %s,
                    %s, %s
                )
                ON CONFLICT (id) DO UPDATE SET
                    outcome_status = EXCLUDED.outcome_status,
                    superseded_by_outcome_id = EXCLUDED.superseded_by_outcome_id,
                    verified_by_officer_id = EXCLUDED.verified_by_officer_id,
                    verified_at = EXCLUDED.verified_at
                """,
                (
                    outcome.outcome_id,
                    outcome.protected_case_id,
                    outcome.referral_id,
                    outcome.partner_code,
                    outcome.external_reference,
                    outcome.issuing_authority,
                    outcome.outcome_status,
                    outcome.outcome_summary,
                    outcome.restricted_evidence_ref,
                    outcome.version,
                    outcome.superseded_by_outcome_id,
                    outcome.verified_by_officer_id,
                    outcome.verified_at,
                    outcome.created_at,
                ),
            )


def pg_save_citizen_response(resp: Any, citizen_user_id: uuid.UUID) -> None:
    with open_backend_service_transaction() as conn:
        with conn.cursor() as cur:
            cur.execute(
                """
                INSERT INTO app.nyaya_citizen_responses (
                    id, protected_case_id, outcome_id, citizen_user_id,
                    response_kind, message, created_at
                ) VALUES (%s, %s, %s, %s, %s, %s, %s)
                ON CONFLICT (id) DO NOTHING
                """,
                (
                    resp.response_id,
                    resp.protected_case_id,
                    resp.outcome_id,
                    citizen_user_id,
                    resp.response_kind,
                    resp.message,
                    resp.created_at,
                ),
            )


def pg_save_appeal(appeal: Any, citizen_user_id: uuid.UUID) -> None:
    with open_backend_service_transaction() as conn:
        with conn.cursor() as cur:
            cur.execute(
                """
                INSERT INTO app.nyaya_appeal_requests (
                    id, protected_case_id, outcome_id, citizen_user_id,
                    appeal_reason, citations, status, created_at, updated_at
                ) VALUES (%s, %s, %s, %s, %s, %s::jsonb, %s, %s, %s)
                ON CONFLICT (id) DO NOTHING
                """,
                (
                    appeal.appeal_id,
                    appeal.protected_case_id,
                    appeal.outcome_id,
                    citizen_user_id,
                    appeal.appeal_reason,
                    json.dumps([c.model_dump(mode="json") for c in appeal.citations]),
                    appeal.status,
                    appeal.created_at,
                    appeal.created_at,
                ),
            )


def pg_save_admin_closure(closure: Any) -> None:
    with open_backend_service_transaction() as conn:
        with conn.cursor() as cur:
            cur.execute(
                """
                INSERT INTO app.nyaya_admin_closures (
                    id, protected_case_id, authorized_by_officer_id,
                    closure_basis, documented_outcome_ids, external_proceeding_note,
                    created_at
                ) VALUES (%s, %s, %s, %s, %s::jsonb, %s, %s)
                ON CONFLICT (protected_case_id) DO NOTHING
                """,
                (
                    closure.closure_id,
                    closure.protected_case_id,
                    closure.authorized_by_officer_id,
                    closure.closure_basis,
                    json.dumps([str(x) for x in closure.documented_outcome_ids]),
                    closure.external_proceeding_note,
                    closure.created_at,
                ),
            )


# ===========================================================================
# AUTHORITATIVE SCOPED POSTGRESQL READ HELPERS (no startup snapshot needed)
# ===========================================================================
def _row_to_case_dict(cur: Any, row: tuple[Any, ...]) -> dict[str, Any]:
    case_id = row[0]
    cur.execute(
        """
        SELECT id, protected_case_id, from_state, to_state,
               actor_kind, reason_code, redacted_note, created_at
        FROM app.nyaya_case_status_history
        WHERE protected_case_id = %s
        ORDER BY created_at ASC
        """,
        (case_id,),
    )
    history = [
        {
            "event_id": h[0],
            "from_state": h[2],
            "to_state": h[3],
            "actor_kind": h[4],
            "reason_code": h[5],
            "redacted_note": h[6],
            "created_at": h[7],
        }
        for h in cur.fetchall()
    ]
    return {
        "case_id": row[0],
        "tracking_ref": row[1],
        "citizen_user_id": row[2],
        "routing_track": row[3],
        "concern_labels": list(row[4] or []),
        "safety_level": row[5],
        "urgent_escalation_required": bool(row[6]),
        "lifecycle_state": row[7],
        "preferred_language": row[8],
        "classifier_source": row[9],
        "classifier_model_id": row[10],
        "policy_reasons": list(row[11] or []),
        "redacted_summary": row[12],
        "confidential_payload_enc_ref": row[13] or "",
        "idempotency_key": row[14],
        "created_at": row[15],
        "updated_at": row[16],
        "status_history": history,
    }


_CASE_SELECT_COLS = """
    id, tracking_ref, citizen_user_id, routing_track, concern_labels,
    safety_level, urgent_escalation_required, lifecycle_state,
    preferred_language, classifier_source, classifier_model_id,
    policy_reasons, redacted_summary, confidential_storage_key,
    idempotency_key, created_at, updated_at
"""


def pg_get_protected_case_by_id(case_id: uuid.UUID) -> dict[str, Any] | None:
    with open_backend_service_transaction() as conn:
        with conn.cursor() as cur:
            cur.execute(
                f"SELECT {_CASE_SELECT_COLS} FROM app.nyaya_protected_cases WHERE id = %s",
                (case_id,),
            )
            row = cur.fetchone()
            return _row_to_case_dict(cur, row) if row is not None else None


def pg_get_protected_case_by_ref(tracking_ref: str) -> dict[str, Any] | None:
    with open_backend_service_transaction() as conn:
        with conn.cursor() as cur:
            cur.execute(
                f"SELECT {_CASE_SELECT_COLS} FROM app.nyaya_protected_cases WHERE tracking_ref = %s",
                (tracking_ref.strip().upper(),),
            )
            row = cur.fetchone()
            return _row_to_case_dict(cur, row) if row is not None else None


def pg_get_protected_case_by_idempotency(
    citizen_user_id: uuid.UUID,
    idempotency_key: str,
) -> dict[str, Any] | None:
    with open_backend_service_transaction() as conn:
        with conn.cursor() as cur:
            cur.execute(
                f"""
                SELECT {_CASE_SELECT_COLS}
                FROM app.nyaya_protected_cases
                WHERE citizen_user_id = %s AND idempotency_key = %s
                """,
                (citizen_user_id, idempotency_key),
            )
            row = cur.fetchone()
            return _row_to_case_dict(cur, row) if row is not None else None


def pg_list_citizen_cases(citizen_user_id: uuid.UUID) -> list[dict[str, Any]]:
    with open_backend_service_transaction() as conn:
        with conn.cursor() as cur:
            cur.execute(
                f"""
                SELECT {_CASE_SELECT_COLS}
                FROM app.nyaya_protected_cases
                WHERE citizen_user_id = %s
                ORDER BY created_at DESC
                """,
                (citizen_user_id,),
            )
            rows = cur.fetchall()
            return [_row_to_case_dict(cur, r) for r in rows]


def pg_list_queue_entries() -> list[dict[str, Any]]:
    with open_backend_service_transaction() as conn:
        with conn.cursor() as cur:
            cur.execute(
                """
                SELECT id, protected_case_id, queue_status, priority_rank,
                       urgent_flag, routing_track, concern_labels, created_at
                FROM app.nyaya_protected_review_queue
                ORDER BY (NOT urgent_flag) ASC, priority_rank ASC, created_at ASC
                """
            )
            return [
                {
                    "queue_id": str(r[0]),
                    "protected_case_id": str(r[1]),
                    "queue_status": r[2],
                    "priority_rank": r[3],
                    "urgent_flag": bool(r[4]),
                    "routing_track": r[5],
                    "concern_labels": list(r[6] or []),
                    "created_at": r[7].isoformat(),
                }
                for r in cur.fetchall()
            ]


# ---------------------------------------------------------------------------
# Module 2 authoritative reads: officer profiles, conflicts, assignments, notes, partners
# ---------------------------------------------------------------------------
_OFFICER_COLS = """
    officer_user_id, display_name, is_active, can_handle_sensitive_cases,
    can_manage_directory, jurisdiction_scope, covered_talukas, specializations,
    availability_status, max_concurrent_cases, active_workload, created_at, updated_at
"""


def _row_to_officer_dict(r: tuple[Any, ...]) -> dict[str, Any]:
    return {
        "officer_user_id": r[0],
        "display_name": r[1],
        "is_active": bool(r[2]),
        "can_handle_sensitive_cases": bool(r[3]),
        "can_manage_directory": bool(r[4]),
        "jurisdiction_scope": r[5],
        "covered_talukas": list(r[6] or []),
        "specializations": list(r[7] or []),
        "availability_status": r[8],
        "max_concurrent_cases": int(r[9]),
        "active_workload": int(r[10]),
        "created_at": r[11],
        "updated_at": r[12],
    }


def pg_list_officer_profiles() -> list[dict[str, Any]]:
    with open_backend_service_transaction() as conn:
        with conn.cursor() as cur:
            cur.execute(f"SELECT {_OFFICER_COLS} FROM app.nyaya_officer_profiles ORDER BY created_at ASC")
            return [_row_to_officer_dict(r) for r in cur.fetchall()]


def pg_get_officer_profile(officer_user_id: uuid.UUID) -> dict[str, Any] | None:
    with open_backend_service_transaction() as conn:
        with conn.cursor() as cur:
            cur.execute(
                f"SELECT {_OFFICER_COLS} FROM app.nyaya_officer_profiles WHERE officer_user_id = %s",
                (officer_user_id,),
            )
            r = cur.fetchone()
            return _row_to_officer_dict(r) if r is not None else None


def pg_has_active_conflict(
    protected_case_id: uuid.UUID,
    officer_user_id: uuid.UUID,
) -> bool:
    with open_backend_service_transaction() as conn:
        with conn.cursor() as cur:
            cur.execute(
                """
                SELECT 1
                FROM app.nyaya_case_conflicts
                WHERE protected_case_id = %s AND officer_user_id = %s AND is_active = true
                LIMIT 1
                """,
                (protected_case_id, officer_user_id),
            )
            return cur.fetchone() is not None


def _row_to_assignment_dict(r: tuple[Any, ...]) -> dict[str, Any]:
    return {
        "assignment_id": r[0],
        "protected_case_id": r[1],
        "officer_user_id": r[2],
        "previous_officer_user_id": r[3],
        "assignment_kind": r[4],
        "assignment_status": r[5],
        "reason_code": r[6],
        "case_version": int(r[7]),
        "created_at": r[8],
    }


def pg_get_active_assignment(protected_case_id: uuid.UUID) -> dict[str, Any] | None:
    with open_backend_service_transaction() as conn:
        with conn.cursor() as cur:
            cur.execute(
                """
                SELECT id, protected_case_id, officer_user_id, previous_officer_user_id,
                       assignment_kind, assignment_status, reason_code, case_version, created_at
                FROM app.nyaya_case_assignments
                WHERE protected_case_id = %s AND assignment_status = 'ACTIVE'
                ORDER BY created_at DESC
                LIMIT 1
                """,
                (protected_case_id,),
            )
            r = cur.fetchone()
            return _row_to_assignment_dict(r) if r is not None else None


def pg_list_assignment_history(protected_case_id: uuid.UUID) -> list[dict[str, Any]]:
    with open_backend_service_transaction() as conn:
        with conn.cursor() as cur:
            cur.execute(
                """
                SELECT id, protected_case_id, officer_user_id, previous_officer_user_id,
                       assignment_kind, assignment_status, reason_code, case_version, created_at
                FROM app.nyaya_case_assignments
                WHERE protected_case_id = %s
                ORDER BY created_at ASC
                """,
                (protected_case_id,),
            )
            return [_row_to_assignment_dict(r) for r in cur.fetchall()]


def pg_list_private_notes(protected_case_id: uuid.UUID) -> list[dict[str, Any]]:
    with open_backend_service_transaction() as conn:
        with conn.cursor() as cur:
            cur.execute(
                """
                SELECT id, protected_case_id, author_officer_user_id, note_text, created_at
                FROM app.nyaya_private_case_notes
                WHERE protected_case_id = %s
                ORDER BY created_at ASC
                """,
                (protected_case_id,),
            )
            return [
                {
                    "note_id": r[0],
                    "protected_case_id": r[1],
                    "author_officer_user_id": r[2],
                    "note_text": r[3],
                    "created_at": r[4],
                }
                for r in cur.fetchall()
            ]


_PARTNER_COLS = """
    id, partner_code, organization_name, partner_class, authority_type,
    can_determine_legal_outcome, legal_jurisdiction, geographic_coverage,
    complaint_types_handled, eligibility_requirements, authorized_referral_channels,
    official_email, official_phone, escalation_contact, source_url,
    verification_document_ref, verification_status, verified_at, expires_at,
    is_active, data_origin, created_at, updated_at
"""


def _row_to_partner_dict(r: tuple[Any, ...]) -> dict[str, Any]:
    return {
        "partner_id": r[0],
        "partner_code": r[1],
        "organization_name": r[2],
        "partner_class": r[3],
        "authority_type": r[4],
        "can_determine_legal_outcome": bool(r[5]),
        "legal_jurisdiction": r[6],
        "geographic_coverage": list(r[7] or []),
        "complaint_types_handled": list(r[8] or []),
        "eligibility_requirements": r[9] or "",
        "authorized_referral_channels": list(r[10] or []),
        "official_email": r[11],
        "official_phone": r[12],
        "escalation_contact": r[13],
        "source_url": r[14],
        "verification_document_ref": r[15],
        "verification_status": r[16],
        "verified_at": r[17],
        "expires_at": r[18],
        "is_active": bool(r[19]),
        "data_origin": r[20],
        "created_at": r[21],
        "updated_at": r[22],
    }


def pg_list_partners() -> list[dict[str, Any]]:
    with open_backend_service_transaction() as conn:
        with conn.cursor() as cur:
            cur.execute(
                f"SELECT {_PARTNER_COLS} FROM app.nyaya_referral_partners ORDER BY partner_code ASC"
            )
            return [_row_to_partner_dict(r) for r in cur.fetchall()]


def pg_get_partner_by_code(partner_code: str) -> dict[str, Any] | None:
    with open_backend_service_transaction() as conn:
        with conn.cursor() as cur:
            cur.execute(
                f"SELECT {_PARTNER_COLS} FROM app.nyaya_referral_partners WHERE partner_code = %s",
                (partner_code.strip().upper(),),
            )
            r = cur.fetchone()
            return _row_to_partner_dict(r) if r is not None else None


# ---------------------------------------------------------------------------
# Module 3 authoritative reads: recommendations, decisions, agent events
# ---------------------------------------------------------------------------
_REC_COLS = """
    id, protected_case_id, tracking_ref, concern_labels, recommended_partners,
    legal_frameworks, citations, missing_information, safety_indicators,
    consent_requirements, draft_referral_text, justification,
    requires_qualified_human_review, approval_status, assistant_source,
    created_at, updated_at
"""


def _row_to_rec_dict(r: tuple[Any, ...]) -> dict[str, Any]:
    safety = r[8] or {}
    return {
        "recommendation_id": r[0],
        "protected_case_id": r[1],
        "tracking_ref": r[2],
        "concern_labels": list(r[3] or []),
        "recommended_partners": list(r[4] or []),
        "legal_frameworks": list(r[5] or []),
        "citations": list(r[6] or []),
        "missing_information": list(r[7] or []),
        "safety_level": safety.get("safety_level", "STANDARD"),
        "urgent_escalation_required": bool(safety.get("urgent", False)),
        "consent_requirements": list(r[9] or []),
        "draft_referral_text": r[10] or "",
        "justification": r[11] or "",
        "requires_qualified_human_review": bool(r[12]),
        "approval_status": r[13],
        "assistant_source": r[14],
        "created_at": r[15],
        "updated_at": r[16],
    }


def pg_get_recommendation(recommendation_id: uuid.UUID) -> dict[str, Any] | None:
    with open_backend_service_transaction() as conn:
        with conn.cursor() as cur:
            cur.execute(
                f"SELECT {_REC_COLS} FROM app.nyaya_recommendations WHERE id = %s",
                (recommendation_id,),
            )
            r = cur.fetchone()
            return _row_to_rec_dict(r) if r is not None else None


def pg_list_recommendations_for_case(protected_case_id: uuid.UUID) -> list[dict[str, Any]]:
    with open_backend_service_transaction() as conn:
        with conn.cursor() as cur:
            cur.execute(
                f"""
                SELECT {_REC_COLS}
                FROM app.nyaya_recommendations
                WHERE protected_case_id = %s
                ORDER BY created_at DESC
                """,
                (protected_case_id,),
            )
            return [_row_to_rec_dict(r) for r in cur.fetchall()]


def pg_list_agent_events(protected_case_id: uuid.UUID) -> list[dict[str, Any]]:
    with open_backend_service_transaction() as conn:
        with conn.cursor() as cur:
            cur.execute(
                """
                SELECT id, protected_case_id, recommendation_id, step_name,
                       step_status, summary, metadata, created_at
                FROM app.nyaya_agent_execution_events
                WHERE protected_case_id = %s
                ORDER BY created_at ASC
                """,
                (protected_case_id,),
            )
            return [
                {
                    "event_id": r[0],
                    "protected_case_id": r[1],
                    "recommendation_id": r[2],
                    "step_name": r[3],
                    "step_status": r[4],
                    "summary": r[5],
                    "metadata": dict(r[6] or {}),
                    "created_at": r[7],
                }
                for r in cur.fetchall()
            ]


def pg_get_latest_decision(recommendation_id: uuid.UUID) -> dict[str, Any] | None:
    with open_backend_service_transaction() as conn:
        with conn.cursor() as cur:
            cur.execute(
                """
                SELECT id, recommendation_id, protected_case_id, officer_user_id,
                       decision, selected_partner_codes, decision_note, created_at
                FROM app.nyaya_recommendation_decisions
                WHERE recommendation_id = %s
                ORDER BY created_at DESC
                LIMIT 1
                """,
                (recommendation_id,),
            )
            r = cur.fetchone()
            if r is None:
                return None
            return {
                "decision_id": r[0],
                "recommendation_id": r[1],
                "protected_case_id": r[2],
                "officer_user_id": r[3],
                "decision": r[4],
                "selected_partner_codes": list(r[5] or []),
                "decision_note": r[6] or "",
                "created_at": r[7],
            }


# ---------------------------------------------------------------------------
# Module 4 authoritative reads & atomic callback claim
# ---------------------------------------------------------------------------
def _row_to_referral_dict(cur: Any, r: tuple[Any, ...]) -> dict[str, Any]:
    ref_id = r[0]
    cur.execute(
        """
        SELECT id, referral_id, partner_code, channel, dispatch_mode,
               outbox_status, attempt_count, max_attempts, idempotency_key,
               last_error_code, updated_at
        FROM app.nyaya_referral_outbox
        WHERE referral_id = %s
        ORDER BY updated_at DESC
        LIMIT 1
        """,
        (ref_id,),
    )
    ob = cur.fetchone()
    outbox = None
    if ob is not None:
        outbox = {
            "outbox_id": ob[0],
            "referral_id": ob[1],
            "partner_code": ob[2],
            "channel": ob[3],
            "dispatch_mode": ob[4],
            "outbox_status": ob[5],
            "attempt_count": int(ob[6]),
            "max_attempts": int(ob[7]),
            "idempotency_key": ob[8],
            "last_error_code": ob[9],
            "updated_at": ob[10],
        }
    return {
        "referral_id": r[0],
        "protected_case_id": r[1],
        "recommendation_id": r[2],
        "partner_code": r[3],
        "partner_class": r[4],
        "approved_channel": r[5],
        "approval_digest": r[6],
        "assignment_id": r[7],
        "case_version": int(r[8]),
        "referral_state": r[9],
        "external_reference": r[10],
        "is_simulated": bool(r[11]),
        "permitted_disclosure_scope": list(r[12] or []),
        "redacted_citizen_status": r[13] or "",
        "idempotency_key": r[14],
        "created_at": r[15],
        "updated_at": r[16],
        "outbox": outbox,
    }


_REF_COLS = """
    id, protected_case_id, recommendation_id, partner_code, partner_class,
    approved_channel, approval_digest, assignment_id, case_version,
    referral_state, external_reference, is_simulated,
    permitted_disclosure_scope, redacted_citizen_status,
    idempotency_key, created_at, updated_at
"""


def pg_get_referral(referral_id: uuid.UUID) -> dict[str, Any] | None:
    with open_backend_service_transaction() as conn:
        with conn.cursor() as cur:
            cur.execute(
                f"SELECT {_REF_COLS} FROM app.nyaya_referrals WHERE id = %s",
                (referral_id,),
            )
            r = cur.fetchone()
            return _row_to_referral_dict(cur, r) if r is not None else None


def pg_get_referral_by_idempotency(idempotency_key: str) -> dict[str, Any] | None:
    with open_backend_service_transaction() as conn:
        with conn.cursor() as cur:
            cur.execute(
                f"SELECT {_REF_COLS} FROM app.nyaya_referrals WHERE idempotency_key = %s",
                (idempotency_key,),
            )
            r = cur.fetchone()
            return _row_to_referral_dict(cur, r) if r is not None else None


def pg_list_referrals_for_case(protected_case_id: uuid.UUID) -> list[dict[str, Any]]:
    with open_backend_service_transaction() as conn:
        with conn.cursor() as cur:
            cur.execute(
                f"""
                SELECT {_REF_COLS}
                FROM app.nyaya_referrals
                WHERE protected_case_id = %s
                ORDER BY created_at ASC
                """,
                (protected_case_id,),
            )
            rows = cur.fetchall()
            return [_row_to_referral_dict(cur, r) for r in rows]


def pg_try_claim_callback_seen(
    event_id: str,
    referral_id: uuid.UUID,
    external_ref: str | None,
) -> bool:
    """Atomically claim a callback event_id in PostgreSQL. Returns False on replay."""
    with open_backend_service_transaction() as conn:
        with conn.cursor() as cur:
            cur.execute(
                """
                INSERT INTO app.nyaya_referral_callbacks_seen (
                    event_id, referral_id, external_reference, verified_signature
                ) VALUES (%s, %s, %s, true)
                ON CONFLICT (event_id) DO NOTHING
                RETURNING event_id
                """,
                (event_id, referral_id, external_ref),
            )
            return cur.fetchone() is not None


def pg_list_deadlines_for_referral(referral_id: uuid.UUID) -> list[dict[str, Any]]:
    with open_backend_service_transaction() as conn:
        with conn.cursor() as cur:
            cur.execute(
                """
                SELECT id, referral_id, protected_case_id, deadline_kind,
                       due_at, alert_status, dedupe_key,
                       escalated_to_independent_review, updated_at
                FROM app.nyaya_referral_deadlines
                WHERE referral_id = %s
                ORDER BY due_at ASC
                """,
                (referral_id,),
            )
            return [
                {
                    "deadline_id": r[0],
                    "referral_id": r[1],
                    "protected_case_id": r[2],
                    "deadline_kind": r[3],
                    "due_at": r[4],
                    "alert_status": r[5],
                    "dedupe_key": r[6],
                    "escalated_to_independent_review": bool(r[7]),
                    "updated_at": r[8],
                }
                for r in cur.fetchall()
            ]


# ---------------------------------------------------------------------------
# Module 5 authoritative reads: outcomes, citizen responses, appeals, closures
# ---------------------------------------------------------------------------
_OUTCOME_COLS = """
    id, protected_case_id, referral_id, partner_code, external_reference,
    issuing_authority, outcome_status, outcome_summary, restricted_evidence_ref,
    version, superseded_by_outcome_id, verified_by_officer_id, verified_at, created_at
"""


def _row_to_outcome_dict(r: tuple[Any, ...]) -> dict[str, Any]:
    return {
        "outcome_id": r[0],
        "protected_case_id": r[1],
        "referral_id": r[2],
        "partner_code": r[3],
        "external_reference": r[4],
        "issuing_authority": r[5],
        "outcome_status": r[6],
        "outcome_summary": r[7],
        "restricted_evidence_ref": r[8],
        "version": int(r[9]),
        "superseded_by_outcome_id": r[10],
        "verified_by_officer_id": r[11],
        "verified_at": r[12],
        "created_at": r[13],
    }


def pg_get_outcome(outcome_id: uuid.UUID) -> dict[str, Any] | None:
    with open_backend_service_transaction() as conn:
        with conn.cursor() as cur:
            cur.execute(
                f"SELECT {_OUTCOME_COLS} FROM app.nyaya_official_outcomes WHERE id = %s",
                (outcome_id,),
            )
            r = cur.fetchone()
            return _row_to_outcome_dict(r) if r is not None else None


def pg_list_outcomes_for_case(protected_case_id: uuid.UUID) -> list[dict[str, Any]]:
    with open_backend_service_transaction() as conn:
        with conn.cursor() as cur:
            cur.execute(
                f"""
                SELECT {_OUTCOME_COLS}
                FROM app.nyaya_official_outcomes
                WHERE protected_case_id = %s
                ORDER BY created_at ASC
                """,
                (protected_case_id,),
            )
            return [_row_to_outcome_dict(r) for r in cur.fetchall()]


def pg_list_citizen_responses_for_case(protected_case_id: uuid.UUID) -> list[dict[str, Any]]:
    with open_backend_service_transaction() as conn:
        with conn.cursor() as cur:
            cur.execute(
                """
                SELECT id, protected_case_id, outcome_id, response_kind, message, created_at
                FROM app.nyaya_citizen_responses
                WHERE protected_case_id = %s
                ORDER BY created_at ASC
                """,
                (protected_case_id,),
            )
            return [
                {
                    "response_id": r[0],
                    "protected_case_id": r[1],
                    "outcome_id": r[2],
                    "response_kind": r[3],
                    "message": r[4] or "",
                    "created_at": r[5],
                }
                for r in cur.fetchall()
            ]


def pg_list_appeals_for_case(protected_case_id: uuid.UUID) -> list[dict[str, Any]]:
    with open_backend_service_transaction() as conn:
        with conn.cursor() as cur:
            cur.execute(
                """
                SELECT id, protected_case_id, outcome_id, appeal_reason,
                       citations, status, created_at
                FROM app.nyaya_appeal_requests
                WHERE protected_case_id = %s
                ORDER BY created_at ASC
                """,
                (protected_case_id,),
            )
            return [
                {
                    "appeal_id": r[0],
                    "protected_case_id": r[1],
                    "outcome_id": r[2],
                    "appeal_reason": r[3],
                    "citations": list(r[4] or []),
                    "status": r[5],
                    "created_at": r[6],
                }
                for r in cur.fetchall()
            ]


def pg_get_admin_closure(protected_case_id: uuid.UUID) -> dict[str, Any] | None:
    with open_backend_service_transaction() as conn:
        with conn.cursor() as cur:
            cur.execute(
                """
                SELECT id, protected_case_id, authorized_by_officer_id,
                       closure_basis, documented_outcome_ids, external_proceeding_note,
                       created_at
                FROM app.nyaya_admin_closures
                WHERE protected_case_id = %s
                """,
                (protected_case_id,),
            )
            r = cur.fetchone()
            if r is None:
                return None
            return {
                "closure_id": r[0],
                "protected_case_id": r[1],
                "authorized_by_officer_id": r[2],
                "closure_basis": r[3],
                "documented_outcome_ids": list(r[4] or []),
                "external_proceeding_note": r[5] or "",
                "created_at": r[6],
            }


def pg_apply_signed_callback_atomic(
    event_id: str,
    ref: Any,
    external_ref: str | None,
    idempotency_key: str,
) -> bool:
    """Atomically claim callback event_id AND persist updated referral state in ONE transaction.

    If persisting the state update fails, the claim rolls back so the callback is never lost.
    Returns False if the event_id was already committed (replay).
    """
    with open_backend_service_transaction() as conn:
        with conn.cursor() as cur:
            cur.execute(
                """
                INSERT INTO app.nyaya_referral_callbacks_seen (
                    event_id, referral_id, external_reference, verified_signature
                ) VALUES (%s, %s, %s, true)
                ON CONFLICT (event_id) DO NOTHING
                RETURNING event_id
                """,
                (event_id, ref.referral_id, external_ref),
            )
            if cur.fetchone() is None:
                return False
            cur.execute(
                """
                UPDATE app.nyaya_referrals
                SET referral_state = %s,
                    external_reference = %s,
                    redacted_citizen_status = %s,
                    updated_at = %s
                WHERE id = %s
                """,
                (
                    ref.referral_state,
                    ref.external_reference,
                    ref.redacted_citizen_status,
                    ref.updated_at,
                    ref.referral_id,
                ),
            )
            if cur.rowcount != 1:
                raise RuntimeError("REFERRAL_STATE_UPDATE_FAILED: Rolling back callback claim.")
            if ref.outbox is not None:
                cur.execute(
                    """
                    UPDATE app.nyaya_referral_outbox
                    SET outbox_status = %s,
                        attempt_count = %s,
                        updated_at = %s
                    WHERE id = %s
                    """,
                    (
                        ref.outbox.outbox_status,
                        ref.outbox.attempt_count,
                        ref.outbox.updated_at,
                        ref.outbox.outbox_id,
                    ),
                )
    return True


def pg_list_active_assignments_for_officer(officer_user_id: uuid.UUID) -> list[dict[str, Any]]:
    with open_backend_service_transaction() as conn:
        with conn.cursor() as cur:
            cur.execute(
                """
                SELECT a.id, a.protected_case_id, a.case_version,
                       c.tracking_ref, c.routing_track, c.concern_labels,
                       c.safety_level, c.urgent_escalation_required,
                       c.lifecycle_state, c.redacted_summary, c.created_at
                FROM app.nyaya_case_assignments a
                JOIN app.nyaya_protected_cases c ON c.id = a.protected_case_id
                WHERE a.officer_user_id = %s
                  AND a.assignment_status = 'ACTIVE'
                ORDER BY c.urgent_escalation_required DESC, c.created_at DESC
                """,
                (officer_user_id,),
            )
            return [
                {
                    "protected_case_id": str(r[1]),
                    "tracking_ref": r[3],
                    "routing_track": r[4],
                    "concern_labels": list(r[5] or []),
                    "safety_level": r[6],
                    "urgent_escalation_required": bool(r[7]),
                    "lifecycle_state": r[8],
                    "redacted_summary": r[9],
                    "assignment_id": str(r[0]),
                    "case_version": int(r[2]),
                    "created_at": r[10].isoformat(),
                }
                for r in cur.fetchall()
            ]
