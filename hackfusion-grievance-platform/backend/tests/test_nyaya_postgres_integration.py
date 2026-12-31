"""Live PostgreSQL integration test for LokSuno Nyaya (Modules 1–5).

Verifies durable persistence across all 6 Nyaya runtime services using the
least-privilege `loksuno_service_worker` role (`DATABASE_URL`), restart recovery
via a fresh service instance, idempotency, conflict prevention, callback replay
protection, and cleanup of ONLY its own synthetic test rows.
"""

from __future__ import annotations

import os
import uuid
from datetime import UTC, datetime, timedelta
from pathlib import Path

import psycopg
import pytest
from dotenv import dotenv_values

from app.core.database import open_backend_service_transaction
from app.features.nyaya.assignment import NyayaCoordinationUnitService
from app.features.nyaya.assistant import NyayaLegalAssistantService
from app.features.nyaya.directory import NyayaReferralDirectoryService
from app.features.nyaya.module2_schemas import (
    AssignmentRequest,
    ConflictDeclarationRequest,
    NyayaOfficerProfileConfig,
)
from app.features.nyaya.module3_schemas import (
    NyayaRecommendationRequest,
    OfficerRecommendationDecisionRequest,
)
from app.features.nyaya.module4_schemas import (
    CreateConfidentialReferralRequest,
    ReferralDeadlineCreate,
    SignedCallbackPayload,
)
from app.features.nyaya.module5_schemas import (
    AdminClosureRequest,
    CitizenResponseRequest,
    RecordOutcomeRequest,
    VerifyOutcomeRequest,
)
from app.features.nyaya.outcomes import NyayaOutcomeAndAppealService
from app.features.nyaya.referrals import NyayaReferralService, sign_callback_payload
from app.features.nyaya.schemas import ProtectedIntakeRequest
from app.features.nyaya.service import NyayaProtectedCaseService

REPO_ROOT = Path(__file__).resolve().parents[2]
ENV_PATH = REPO_ROOT / ".env"


def _get_migration_url() -> str | None:
    if os.environ.get("SUPABASE_MIGRATION_DATABASE_URL"):
        return os.environ["SUPABASE_MIGRATION_DATABASE_URL"]
    if ENV_PATH.exists():
        vals = dotenv_values(ENV_PATH)
        return vals.get("SUPABASE_MIGRATION_DATABASE_URL")
    return None


@pytest.mark.skipif(
    not ENV_PATH.exists() and not os.environ.get("DATABASE_URL"),
    reason="No Supabase DATABASE_URL configured for live Postgres integration test.",
)
def test_nyaya_full_stack_postgres_persistence_and_restart_recovery() -> None:
    mig_url = _get_migration_url()
    assert mig_url, "SUPABASE_MIGRATION_DATABASE_URL required for isolated synthetic cleanup."

    # Verify runtime role remains least-privilege & record baseline grievance count
    with open_backend_service_transaction() as conn:
        with conn.cursor() as cur:
            cur.execute(
                "SELECT current_user, rolsuper, rolbypassrls "
                "FROM pg_roles WHERE rolname = current_user"
            )
            role_name, rolsuper, rolbypassrls = cur.fetchone()
            assert role_name == "loksuno_service_worker"
            assert rolsuper is False
            assert rolbypassrls is False
            cur.execute("SELECT COUNT(*) FROM app.grievances")
            grievances_before = cur.fetchone()[0]

    citizen_id = uuid.uuid4()
    conflicted_officer_id = uuid.uuid4()
    officer_id = uuid.uuid4()
    idem_key = f"pg-int-{uuid.uuid4().hex[:10]}"
    cb_secret = "pg-int-cb-secret"
    cb_event_id = f"cb-pg-{uuid.uuid4().hex[:10]}"

    case_id: uuid.UUID | None = None
    partner_codes_inserted: list[str] = []
    rec_id: uuid.UUID | None = None
    ref_id: uuid.UUID | None = None

    try:
        # Build all 6 services wired to durable PostgreSQL
        cases = NyayaProtectedCaseService(use_postgres=True)
        coord = NyayaCoordinationUnitService(cases, use_postgres=True)
        directory = NyayaReferralDirectoryService(seed_synthetic=True, use_postgres=True)
        assistant = NyayaLegalAssistantService(cases, coord, directory, use_postgres=True)
        referrals = NyayaReferralService(
            cases,
            coord,
            directory,
            assistant,
            callback_secret=cb_secret,
            live_referrals_enabled=False,
            use_postgres=True,
        )
        outcomes = NyayaOutcomeAndAppealService(cases, coord, referrals, use_postgres=True)

        # Persist the seeded synthetic partners used in this test
        for p in directory.search_partners(only_active=True):
            partner_codes_inserted.append(p.partner_code)

        # 1. Module 1: Protected case creation & idempotent retry
        case = cases.submit_protected_intake(
            citizen_user_id=citizen_id,
            payload=ProtectedIntakeRequest(
                complaint_text=(
                    "SYNTHETIC PG INTEGRATION TEST: My supervisor is subjecting me to "
                    "repeated workplace sexual harassment at a municipal office."
                ),
                idempotency_key=idem_key,
            ),
        )
        case_id = case.case_id
        case_retry = cases.submit_protected_intake(
            citizen_user_id=citizen_id,
            payload=ProtectedIntakeRequest(
                complaint_text="SYNTHETIC PG INTEGRATION TEST retry",
                idempotency_key=idem_key,
            ),
        )
        assert case_retry.case_id == case.case_id
        assert case_retry.deduplicated_existing is True

        # 2. Module 2: Officer profiles, conflict block, assignment & private note
        coord.upsert_officer_profile(
            NyayaOfficerProfileConfig(
                officer_user_id=conflicted_officer_id,
                display_name="PG Conflicted Officer",
                can_handle_sensitive_cases=True,
                specializations=["sexual_harassment", "workplace_harassment"],  # type: ignore[list-item]
            )
        )
        coord.upsert_officer_profile(
            NyayaOfficerProfileConfig(
                officer_user_id=officer_id,
                display_name="PG Primary Officer",
                can_handle_sensitive_cases=True,
                specializations=["sexual_harassment", "workplace_harassment"],  # type: ignore[list-item]
            )
        )
        coord.declare_conflict(
            actor_user_id=officer_id,
            payload=ConflictDeclarationRequest(
                protected_case_id=case.case_id,
                officer_user_id=conflicted_officer_id,
                conflict_type="NAMED_IN_COMPLAINT",
                reason_redacted="Synthetic conflict test",
            ),
        )
        blocked = coord.assign_case(
            AssignmentRequest(
                protected_case_id=case.case_id,
                preferred_officer_user_id=conflicted_officer_id,
            )
        )
        assert blocked.assigned is False
        assert blocked.escalated_unassigned is True

        assigned = coord.assign_case(
            AssignmentRequest(
                protected_case_id=case.case_id,
                preferred_officer_user_id=officer_id,
            )
        )
        assert assigned.assigned is True
        coord.add_private_note(
            protected_case_id=case.case_id,
            officer_user_id=officer_id,
            note_text="Synthetic confidential note persisted to PostgreSQL.",
        )

        # 3. Module 3: Recommendation, agent events & approval decision
        rec = assistant.generate_recommendation(
            protected_case_id=case.case_id,
            officer_user_id=officer_id,
            req=NyayaRecommendationRequest(
                jurisdiction="Nanded District",
                include_synthetic_partners=True,
            ),
        )
        rec_id = rec.recommendation_id
        assistant.decide_recommendation(
            recommendation_id=rec.recommendation_id,
            officer_user_id=officer_id,
            payload=OfficerRecommendationDecisionRequest(
                decision="APPROVE",
                decision_note="Synthetic PG approval",
            ),
        )

        # 4. Module 4: Referral, outbox, simulated dispatch, callback & deadline
        partners_map = {p.partner_code: p for p in directory.search_partners(only_active=True)}
        statutory = next(
            p for p in rec.recommended_partners if p.partner_class == "STATUTORY_AUTHORITY"
        )
        ref = referrals.create_referral(
            officer_user_id=officer_id,
            req=CreateConfidentialReferralRequest(
                protected_case_id=case.case_id,
                recommendation_id=rec.recommendation_id,
                partner_code=statutory.partner_code,
                approved_channel=partners_map[statutory.partner_code].authorized_referral_channels[0],
                draft_text=rec.draft_referral_text,
                consent_confirmed=True,
                idempotency_key=f"pg-ref-{uuid.uuid4().hex[:8]}",
            ),
        )
        ref_id = ref.referral_id
        referrals.dispatch_simulated(referral_id=ref.referral_id, officer_user_id=officer_id)

        sig = sign_callback_payload(
            secret=cb_secret,
            event_id=cb_event_id,
            referral_id=ref.referral_id,
            partner_code=statutory.partner_code,
            external_reference="EXT-PG-001",
            update_kind="ACKNOWLEDGED",
        )
        referrals.handle_signed_callback(
            SignedCallbackPayload(
                event_id=cb_event_id,
                referral_id=ref.referral_id,
                partner_code=statutory.partner_code,
                external_reference="EXT-PG-001",
                update_kind="ACKNOWLEDGED",
                summary="Synthetic acknowledgment callback",
                signature=sig,
            )
        )
        referrals.schedule_deadline(
            referral_id=ref.referral_id,
            officer_user_id=officer_id,
            payload=ReferralDeadlineCreate(
                deadline_kind="PENDING_ACKNOWLEDGMENT",
                due_at=datetime.now(UTC) + timedelta(days=5),
                dedupe_key=f"pg-dl-{uuid.uuid4().hex[:8]}",
            ),
        )

        # 5. Module 5: Outcome, verification, citizen acknowledgement/appeal & admin closure
        outcome = outcomes.record_outcome(
            officer_user_id=officer_id,
            req=RecordOutcomeRequest(
                protected_case_id=case.case_id,
                referral_id=ref.referral_id,
                partner_code=statutory.partner_code,
                external_reference="EXT-PG-001",
                issuing_authority="Synthetic Internal Committee",
                outcome_summary="Synthetic inquiry report submitted for human review.",
                restricted_evidence_ref="private://nyaya/pg-int/outcome.pdf",
            ),
        )
        outcomes.verify_outcome(
            outcome_id=outcome.outcome_id,
            officer_user_id=officer_id,
            req=VerifyOutcomeRequest(
                verified=True,
                verification_note="Verified synthetic authority document.",
            ),
        )
        outcomes.submit_citizen_response(
            citizen_user_id=citizen_id,
            tracking_ref=case.tracking_ref,
            req=CitizenResponseRequest(
                outcome_id=outcome.outcome_id,
                response_kind="REQUEST_APPEAL_ASSISTANCE",
                message="Synthetic request for appeal guidance.",
            ),
        )
        outcomes.authorize_admin_closure(
            protected_case_id=case.case_id,
            officer_user_id=officer_id,
            req=AdminClosureRequest(
                closure_basis="Synthetic administrative handoff complete; appeal remains tracked.",
                external_proceeding_note="External statutory proceeding independent of LokSuno.",
            ),
        )

        # 6. Restart recovery: fresh instance loads durable state from PostgreSQL
        restarted_cases = NyayaProtectedCaseService(use_postgres=True)
        loaded_count = restarted_cases.reload_from_postgres()
        assert loaded_count >= 1
        recovered = restarted_cases.get_case_for_actor(
            tracking_ref=case.tracking_ref,
            actor_user_id=citizen_id,
            actor_role="citizen",
        )
        assert recovered is not None
        assert recovered.case_id == case.case_id
        assert recovered.tracking_ref == case.tracking_ref
        assert len(recovered.status_history) >= 3

        # 7. Verify rows exist in PostgreSQL across all 6 module table groups
        with open_backend_service_transaction() as conn:
            with conn.cursor() as cur:
                checks = [
                    ("SELECT COUNT(*) FROM app.nyaya_protected_cases WHERE id = %s", (case.case_id,)),
                    ("SELECT COUNT(*) FROM app.nyaya_protected_review_queue WHERE protected_case_id = %s", (case.case_id,)),
                    ("SELECT COUNT(*) FROM app.nyaya_officer_profiles WHERE officer_user_id = %s", (officer_id,)),
                    ("SELECT COUNT(*) FROM app.nyaya_case_conflicts WHERE protected_case_id = %s", (case.case_id,)),
                    ("SELECT COUNT(*) FROM app.nyaya_case_assignments WHERE protected_case_id = %s", (case.case_id,)),
                    ("SELECT COUNT(*) FROM app.nyaya_private_case_notes WHERE protected_case_id = %s", (case.case_id,)),
                    ("SELECT COUNT(*) FROM app.nyaya_recommendations WHERE id = %s", (rec.recommendation_id,)),
                    ("SELECT COUNT(*) FROM app.nyaya_recommendation_decisions WHERE recommendation_id = %s", (rec.recommendation_id,)),
                    ("SELECT COUNT(*) FROM app.nyaya_agent_execution_events WHERE protected_case_id = %s", (case.case_id,)),
                    ("SELECT COUNT(*) FROM app.nyaya_referrals WHERE id = %s", (ref.referral_id,)),
                    ("SELECT COUNT(*) FROM app.nyaya_referral_outbox WHERE referral_id = %s", (ref.referral_id,)),
                    ("SELECT COUNT(*) FROM app.nyaya_referral_callbacks_seen WHERE event_id = %s", (cb_event_id,)),
                    ("SELECT COUNT(*) FROM app.nyaya_referral_deadlines WHERE referral_id = %s", (ref.referral_id,)),
                    ("SELECT COUNT(*) FROM app.nyaya_official_outcomes WHERE protected_case_id = %s", (case.case_id,)),
                    ("SELECT COUNT(*) FROM app.nyaya_citizen_responses WHERE protected_case_id = %s", (case.case_id,)),
                    ("SELECT COUNT(*) FROM app.nyaya_appeal_requests WHERE protected_case_id = %s", (case.case_id,)),
                    ("SELECT COUNT(*) FROM app.nyaya_admin_closures WHERE protected_case_id = %s", (case.case_id,)),
                ]
                for sql, params in checks:
                    cur.execute(sql, params)
                    assert cur.fetchone()[0] >= 1, f"Expected persisted row for: {sql}"

    finally:
        # Clean up ONLY this test's synthetic rows; never touch existing grievances!
        with psycopg.connect(mig_url, autocommit=True) as conn:
            with conn.cursor() as cur:
                if case_id is not None:
                    cur.execute("DELETE FROM app.nyaya_admin_closures WHERE protected_case_id = %s", (case_id,))
                    cur.execute("DELETE FROM app.nyaya_appeal_requests WHERE protected_case_id = %s", (case_id,))
                    cur.execute("DELETE FROM app.nyaya_citizen_responses WHERE protected_case_id = %s", (case_id,))
                    cur.execute("DELETE FROM app.nyaya_official_outcomes WHERE protected_case_id = %s", (case_id,))
                    cur.execute("DELETE FROM app.nyaya_referral_deadlines WHERE protected_case_id = %s", (case_id,))
                if ref_id is not None:
                    cur.execute("DELETE FROM app.nyaya_referral_callbacks_seen WHERE referral_id = %s", (ref_id,))
                    cur.execute("DELETE FROM app.nyaya_referral_outbox WHERE referral_id = %s", (ref_id,))
                    cur.execute("DELETE FROM app.nyaya_referrals WHERE id = %s", (ref_id,))
                if case_id is not None:
                    cur.execute("DELETE FROM app.nyaya_agent_execution_events WHERE protected_case_id = %s", (case_id,))
                if rec_id is not None:
                    cur.execute("DELETE FROM app.nyaya_recommendation_decisions WHERE recommendation_id = %s", (rec_id,))
                    cur.execute("DELETE FROM app.nyaya_recommendations WHERE id = %s", (rec_id,))
                if case_id is not None:
                    cur.execute("DELETE FROM app.nyaya_private_case_notes WHERE protected_case_id = %s", (case_id,))
                    cur.execute("DELETE FROM app.nyaya_case_assignments WHERE protected_case_id = %s", (case_id,))
                    cur.execute("DELETE FROM app.nyaya_case_conflicts WHERE protected_case_id = %s", (case_id,))
                    cur.execute("DELETE FROM app.nyaya_protected_review_queue WHERE protected_case_id = %s", (case_id,))
                    cur.execute("DELETE FROM app.nyaya_case_status_history WHERE protected_case_id = %s", (case_id,))
                    cur.execute("DELETE FROM app.nyaya_protected_cases WHERE id = %s", (case_id,))
                cur.execute(
                    "DELETE FROM app.nyaya_officer_profiles WHERE officer_user_id = ANY(%s)",
                    ([officer_id, conflicted_officer_id],),
                )
                if partner_codes_inserted:
                    cur.execute(
                        "DELETE FROM app.nyaya_referral_partners WHERE partner_code = ANY(%s)",
                        (partner_codes_inserted,),
                    )
                cur.execute("SELECT COUNT(*) FROM app.grievances")
                grievances_after = cur.fetchone()[0]
                assert grievances_after == grievances_before, (
                    f"Existing grievances changed: before={grievances_before}, after={grievances_after}"
                )


def test_nyaya_cross_instance_recovery_rls_concurrency_and_outage(monkeypatch: pytest.MonkeyPatch) -> None:
    """Acceptance test: fresh-instance recovery across all 6 services, cross-instance
    visibility of revoked assignments, concurrent callback claim deduplication,
    distinct-identity PostgreSQL RLS, and fail-safe DB outage behavior.
    """
    from concurrent.futures import ThreadPoolExecutor

    import app.features.nyaya.pg_store as pg_store

    mig_url = _get_migration_url()
    assert mig_url, "SUPABASE_MIGRATION_DATABASE_URL required for isolated RLS & cleanup."

    citizen_id = uuid.uuid4()
    other_citizen_id = uuid.uuid4()
    officer_a = uuid.uuid4()
    officer_b = uuid.uuid4()
    unrelated_officer = uuid.uuid4()
    admin_id = uuid.uuid4()
    cb_secret = "pg-accept-secret"
    cb_event_id = f"cb-acc-{uuid.uuid4().hex[:10]}"

    case_id: uuid.UUID | None = None
    partner_codes_inserted: list[str] = []
    rec_id: uuid.UUID | None = None
    ref_id: uuid.UUID | None = None

    with open_backend_service_transaction() as conn:
        with conn.cursor() as cur:
            cur.execute("SELECT COUNT(*) FROM app.grievances")
            grievances_before = cur.fetchone()[0]

    try:
        # Instance set A (writes full lifecycle)
        cases_a = NyayaProtectedCaseService(use_postgres=True)
        coord_a = NyayaCoordinationUnitService(cases_a, use_postgres=True)
        dir_a = NyayaReferralDirectoryService(seed_synthetic=True, use_postgres=True)
        asst_a = NyayaLegalAssistantService(cases_a, coord_a, dir_a, use_postgres=True)
        ref_a = NyayaReferralService(
            cases_a,
            coord_a,
            dir_a,
            asst_a,
            callback_secret=cb_secret,
            live_referrals_enabled=False,
            use_postgres=True,
        )
        out_a = NyayaOutcomeAndAppealService(cases_a, coord_a, ref_a, use_postgres=True)
        partner_codes_inserted = [p.partner_code for p in dir_a.search_partners(only_active=True)]

        case = cases_a.submit_protected_intake(
            citizen_user_id=citizen_id,
            payload=ProtectedIntakeRequest(
                complaint_text=(
                    "SYNTHETIC ACCEPTANCE TEST: Workplace sexual harassment reported "
                    "for restart-recovery and distinct-identity RLS verification."
                ),
                idempotency_key=f"acc-{uuid.uuid4().hex[:10]}",
            ),
        )
        case_id = case.case_id

        for oid, name in [(officer_a, "Officer A"), (officer_b, "Officer B")]:
            coord_a.upsert_officer_profile(
                NyayaOfficerProfileConfig(
                    officer_user_id=oid,
                    display_name=name,
                    can_handle_sensitive_cases=True,
                    specializations=["sexual_harassment", "workplace_harassment"],  # type: ignore[list-item]
                )
            )
        assigned_a = coord_a.assign_case(
            AssignmentRequest(protected_case_id=case_id, preferred_officer_user_id=officer_a)
        )
        assert assigned_a.assigned is True
        coord_a.add_private_note(
            protected_case_id=case_id,
            officer_user_id=officer_a,
            note_text="Acceptance private note.",
        )
        rec = asst_a.generate_recommendation(
            protected_case_id=case_id,
            officer_user_id=officer_a,
            req=NyayaRecommendationRequest(
                jurisdiction="Nanded District",
                include_synthetic_partners=True,
            ),
        )
        rec_id = rec.recommendation_id
        asst_a.decide_recommendation(
            recommendation_id=rec_id,
            officer_user_id=officer_a,
            payload=OfficerRecommendationDecisionRequest(
                decision="APPROVE",
                decision_note="Approved in Instance A",
            ),
        )
        partners_map = {p.partner_code: p for p in dir_a.search_partners(only_active=True)}
        statutory = next(
            p for p in rec.recommended_partners if p.partner_class == "STATUTORY_AUTHORITY"
        )
        ref = ref_a.create_referral(
            officer_user_id=officer_a,
            req=CreateConfidentialReferralRequest(
                protected_case_id=case_id,
                recommendation_id=rec_id,
                partner_code=statutory.partner_code,
                approved_channel=partners_map[statutory.partner_code].authorized_referral_channels[0],
                draft_text=rec.draft_referral_text,
                consent_confirmed=True,
                idempotency_key=f"acc-ref-{uuid.uuid4().hex[:8]}",
            ),
        )
        ref_id = ref.referral_id
        ref_a.dispatch_simulated(referral_id=ref_id, officer_user_id=officer_a)
        outcome = out_a.record_outcome(
            officer_user_id=officer_a,
            req=RecordOutcomeRequest(
                protected_case_id=case_id,
                referral_id=ref_id,
                partner_code=statutory.partner_code,
                external_reference="EXT-ACC-001",
                issuing_authority="Synthetic IC",
                outcome_summary="Synthetic verified outcome for recovery test.",
                restricted_evidence_ref="private://nyaya/acc/outcome.pdf",
            ),
        )
        out_a.verify_outcome(
            outcome_id=outcome.outcome_id,
            officer_user_id=officer_a,
            req=VerifyOutcomeRequest(verified=True, verification_note="Verified in Instance A"),
        )
        out_a.authorize_admin_closure(
            protected_case_id=case_id,
            officer_user_id=officer_a,
            req=AdminClosureRequest(
                closure_basis="Synthetic acceptance closure.",
                external_proceeding_note="External proceeding remains separate.",
            ),
        )

        # ---- 1. Fresh Instance B (zero in-memory state, simulates full restart) ----
        cases_b = NyayaProtectedCaseService(use_postgres=True)
        coord_b = NyayaCoordinationUnitService(cases_b, use_postgres=True)
        dir_b = NyayaReferralDirectoryService(seed_synthetic=False, use_postgres=True)
        asst_b = NyayaLegalAssistantService(cases_b, coord_b, dir_b, use_postgres=True)
        ref_b = NyayaReferralService(
            cases_b,
            coord_b,
            dir_b,
            asst_b,
            callback_secret=cb_secret,
            live_referrals_enabled=False,
            use_postgres=True,
        )
        out_b = NyayaOutcomeAndAppealService(cases_b, coord_b, ref_b, use_postgres=True)

        rec_case_b = cases_b.get_case_for_actor(
            tracking_ref=case.tracking_ref,
            actor_user_id=citizen_id,
            actor_role="citizen",
        )
        assert rec_case_b is not None and rec_case_b.case_id == case_id
        assert coord_b.is_assigned_authorized_officer(
            protected_case_id=case_id, officer_user_id=officer_a
        ) is True
        assert len(coord_b.list_private_notes(protected_case_id=case_id, officer_user_id=officer_a)) == 1
        assert len(dir_b.search_partners(only_active=True)) >= 1
        assert len(asst_b.list_case_recommendations(case_id, officer_user_id=officer_a)) == 1
        assert len(asst_b.list_case_events(case_id, officer_user_id=officer_a)) >= 1
        assert len(ref_b.list_case_referrals(protected_case_id=case_id, officer_user_id=officer_a)) == 1
        assert len(ref_b.list_citizen_referral_statuses(citizen_user_id=citizen_id, tracking_ref=case.tracking_ref)) == 1
        assert len(out_b.list_citizen_outcomes(citizen_user_id=citizen_id, tracking_ref=case.tracking_ref)) == 1
        assert out_b.get_admin_closure(case_id) is not None

        # ---- 2. Unauthorized access denied in fresh Instance B ----
        with pytest.raises(PermissionError):
            cases_b.get_case_for_actor(
                tracking_ref=case.tracking_ref,
                actor_user_id=other_citizen_id,
                actor_role="citizen",
            )
        with pytest.raises(PermissionError):
            asst_b.list_case_recommendations(case_id, officer_user_id=unrelated_officer)
        with pytest.raises(PermissionError):
            ref_b.list_case_referrals(protected_case_id=case_id, officer_user_id=unrelated_officer)

        # ---- 3. Cross-instance visibility: revoke Officer A -> reassign to Officer B ----
        reassigned = coord_a.assign_case(
            AssignmentRequest(
                protected_case_id=case_id,
                preferred_officer_user_id=officer_b,
                reason_code="REVOKED_FOR_TEST",
            )
        )
        assert reassigned.assigned is True
        assert coord_b.is_assigned_authorized_officer(
            protected_case_id=case_id, officer_user_id=officer_a
        ) is False
        assert coord_b.is_assigned_authorized_officer(
            protected_case_id=case_id, officer_user_id=officer_b
        ) is True

        # ---- 4. Concurrent callback claim deduplication (strictly 1 succeeds) ----
        def _try_claim(_: int) -> bool:
            return pg_store.pg_try_claim_callback_seen(cb_event_id, ref_id, "EXT-ACC-001")  # type: ignore[arg-type]

        with ThreadPoolExecutor(max_workers=2) as pool:
            claim_results = list(pool.map(_try_claim, [1, 2]))
        assert sorted(claim_results) == [False, True]

        # ---- 5. Live PostgreSQL RLS with distinct JWT identities ----
        with psycopg.connect(mig_url) as conn:
            with conn.cursor() as cur:
                def _rls_count(user_id: uuid.UUID, role: str) -> int:
                    cur.execute("SAVEPOINT rls_chk")
                    cur.execute("SET LOCAL ROLE authenticated")
                    cur.execute(
                        "SELECT set_config('request.jwt.claims', %s, true)",
                        (f'{{"sub":"{user_id}","role":"authenticated","app_role":"{role}"}}',),
                    )
                    cur.execute(
                        "SELECT COUNT(*) FROM app.nyaya_protected_cases WHERE id = %s",
                        (case_id,),
                    )
                    cnt = int(cur.fetchone()[0])
                    cur.execute("ROLLBACK TO SAVEPOINT rls_chk")
                    return cnt

                assert _rls_count(citizen_id, "citizen") == 1
                assert _rls_count(other_citizen_id, "citizen") == 0
                assert _rls_count(unrelated_officer, "officer") == 0
                assert _rls_count(admin_id, "admin") == 0
            conn.rollback()

        # ---- 6. Database outage fails safely (never returns stale cached memory) ----
        from contextlib import contextmanager

        @contextmanager
        def _failing_tx():
            raise RuntimeError("SIMULATED_DB_OUTAGE")
            yield  # pragma: no cover

        monkeypatch.setattr(pg_store, "open_backend_service_transaction", _failing_tx)
        with pytest.raises(RuntimeError, match="SIMULATED_DB_OUTAGE"):
            cases_a.get_case_for_actor(
                tracking_ref=case.tracking_ref,
                actor_user_id=citizen_id,
                actor_role="citizen",
            )
        with pytest.raises(RuntimeError, match="SIMULATED_DB_OUTAGE"):
            coord_a.is_assigned_authorized_officer(
                protected_case_id=case_id, officer_user_id=officer_b
            )
        with pytest.raises(RuntimeError, match="SIMULATED_DB_OUTAGE"):
            dir_a.search_partners(only_active=True)
        with pytest.raises(RuntimeError, match="SIMULATED_DB_OUTAGE"):
            asst_a.list_case_recommendations(case_id, officer_user_id=officer_b)
        with pytest.raises(RuntimeError, match="SIMULATED_DB_OUTAGE"):
            ref_a.list_case_referrals(protected_case_id=case_id, officer_user_id=officer_b)
        with pytest.raises(RuntimeError, match="SIMULATED_DB_OUTAGE"):
            out_a.get_admin_closure(case_id)

        # ---- 7. Atomic callback claim rollback: failed referral UPDATE must NOT keep claim ----
        monkeypatch.undo()
        bad_event_id = f"cb-rollback-{uuid.uuid4().hex[:10]}"
        fake_ref = ref.model_copy(update={"referral_id": uuid.uuid4()})
        with pytest.raises(Exception):
            pg_store.pg_apply_signed_callback_atomic(
                bad_event_id, fake_ref, "EXT-MISSING", f"idem-{bad_event_id}"
            )
        with open_backend_service_transaction() as conn:
            with conn.cursor() as cur:
                cur.execute(
                    "SELECT COUNT(*) FROM app.nyaya_referral_callbacks_seen WHERE event_id = %s",
                    (bad_event_id,),
                )
                assert cur.fetchone()[0] == 0, "Callback claim MUST roll back when state update fails!"

    finally:
        monkeypatch.undo()
        with psycopg.connect(mig_url, autocommit=True) as conn:
            with conn.cursor() as cur:
                if case_id is not None:
                    cur.execute("DELETE FROM app.nyaya_admin_closures WHERE protected_case_id = %s", (case_id,))
                    cur.execute("DELETE FROM app.nyaya_appeal_requests WHERE protected_case_id = %s", (case_id,))
                    cur.execute("DELETE FROM app.nyaya_citizen_responses WHERE protected_case_id = %s", (case_id,))
                    cur.execute("DELETE FROM app.nyaya_official_outcomes WHERE protected_case_id = %s", (case_id,))
                    cur.execute("DELETE FROM app.nyaya_referral_deadlines WHERE protected_case_id = %s", (case_id,))
                if ref_id is not None:
                    cur.execute("DELETE FROM app.nyaya_referral_callbacks_seen WHERE referral_id = %s", (ref_id,))
                    cur.execute("DELETE FROM app.nyaya_referral_outbox WHERE referral_id = %s", (ref_id,))
                    cur.execute("DELETE FROM app.nyaya_referrals WHERE id = %s", (ref_id,))
                if case_id is not None:
                    cur.execute("DELETE FROM app.nyaya_agent_execution_events WHERE protected_case_id = %s", (case_id,))
                if rec_id is not None:
                    cur.execute("DELETE FROM app.nyaya_recommendation_decisions WHERE recommendation_id = %s", (rec_id,))
                    cur.execute("DELETE FROM app.nyaya_recommendations WHERE id = %s", (rec_id,))
                if case_id is not None:
                    cur.execute("DELETE FROM app.nyaya_private_case_notes WHERE protected_case_id = %s", (case_id,))
                    cur.execute("DELETE FROM app.nyaya_case_assignments WHERE protected_case_id = %s", (case_id,))
                    cur.execute("DELETE FROM app.nyaya_case_conflicts WHERE protected_case_id = %s", (case_id,))
                    cur.execute("DELETE FROM app.nyaya_protected_review_queue WHERE protected_case_id = %s", (case_id,))
                    cur.execute("DELETE FROM app.nyaya_case_status_history WHERE protected_case_id = %s", (case_id,))
                    cur.execute("DELETE FROM app.nyaya_protected_cases WHERE id = %s", (case_id,))
                cur.execute(
                    "DELETE FROM app.nyaya_officer_profiles WHERE officer_user_id = ANY(%s)",
                    ([officer_a, officer_b],),
                )
                if partner_codes_inserted:
                    cur.execute(
                        "DELETE FROM app.nyaya_referral_partners WHERE partner_code = ANY(%s)",
                        (partner_codes_inserted,),
                    )
                cur.execute("SELECT COUNT(*) FROM app.grievances")
                grievances_after = cur.fetchone()[0]
                assert grievances_after == grievances_before
