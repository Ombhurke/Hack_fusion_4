"""D3 Day 1 tests: Policy rules, authority, expiry, B3 eligibility & B4 execution."""

from __future__ import annotations

import uuid
from collections.abc import Iterator
from contextlib import contextmanager
from datetime import UTC, datetime, timedelta
from typing import Any
from unittest.mock import patch

import pytest
from fastapi import HTTPException
from fastapi.testclient import TestClient

from app.core.auth import AuthenticatedCitizen, get_current_citizen
from app.core.config import Settings
from app.features.access_hierarchy.service import resolve_actor_tier
from app.features.status_transitions.policy_engine import (
    CategoryPolicySnapshot,
    OperationalEligibilityRequest,
    ProposedOperationalActionRequest,
    StaffAuthoritySnapshot,
    compute_operational_action_digest,
    evaluate_operational_eligibility,
    execute_proposed_operational_action,
)
from app.features.status_transitions.service import _check_transition_policy
from app.main import create_app

DEPT_A = uuid.UUID("00000000-0000-4000-8000-00000000d001")
DEPT_B = uuid.UUID("00000000-0000-4000-8000-00000000d002")
JUR_1 = uuid.UUID("00000000-0000-4000-8000-00000000a001")
JUR_2 = uuid.UUID("00000000-0000-4000-8000-00000000a002")
ACTOR_ID = uuid.UUID("00000000-0000-4000-8000-000000000201")
OTHER_ID = uuid.UUID("00000000-0000-4000-8000-000000000202")
GID = uuid.UUID("00000000-0000-4000-8000-000000009001")


def _cat(
    *,
    category_id: str = "CAT-ROUTINE",
    sensitive: bool = False,
    identity_hiding: bool = False,
    auto_resolution_allowed: bool = True,
    dept_id: uuid.UUID = DEPT_A,
    is_active: bool = True,
) -> CategoryPolicySnapshot:
    return CategoryPolicySnapshot(
        category_id=category_id,
        category_name="Civic Maintenance",
        responsible_department_id=dept_id,
        sla_days=3,
        sensitive=sensitive,
        identity_hiding=identity_hiding,
        default_priority="MEDIUM",
        auto_resolution_allowed=auto_resolution_allowed,
        is_active=is_active,
    )


def _staff(
    *,
    role: str = "officer",
    dept_id: uuid.UUID | None = DEPT_A,
    jur_id: uuid.UUID | None = JUR_1,
    is_active: bool = True,
    expires_at: datetime | None = None,
) -> StaffAuthoritySnapshot:
    return StaffAuthoritySnapshot(
        user_id=ACTOR_ID,
        role=role,
        department_id=dept_id,
        jurisdiction_id=jur_id,
        is_active=is_active,
        expires_at=expires_at,
    )


def test_b3_eligible_routine_case_allows_auto_resolve() -> None:
    """Eligible non-sensitive routine case with high confidence & evidence passes B3."""
    decision = evaluate_operational_eligibility(
        OperationalEligibilityRequest(
            grievance_id=GID,
            tracking_ref="LS-2026-D301",
            category_policy=_cat(auto_resolution_allowed=True),
            department_id=DEPT_A,
            jurisdiction_id=JUR_1,
            current_status="IN_PROGRESS",
            requested_action="AUTO_RESOLVE",
            target_status="RESOLVED",
            actor_user_id=ACTOR_ID,
            actor_kind="agent",
            confidence=0.92,
            evidence_sufficient=True,
        )
    )
    assert decision.eligible is True
    assert decision.outcome == "ELIGIBLE"
    assert decision.rule_code == "ELIGIBLE_ROUTINE_AUTO_RESOLVE"
    assert decision.allowed_action == "AUTO_RESOLVE_TO_RESOLVED"
    assert decision.requires_human_review is False


def test_b3_sensitive_case_blocked_even_at_high_confidence() -> None:
    """Sensitive case stays in human review even when AI confidence is 0.99."""
    decision = evaluate_operational_eligibility(
        OperationalEligibilityRequest(
            grievance_id=GID,
            tracking_ref="LS-2026-SENS",
            category_policy=_cat(sensitive=True, auto_resolution_allowed=False),
            department_id=DEPT_A,
            jurisdiction_id=JUR_1,
            current_status="IN_PROGRESS",
            requested_action="AUTO_RESOLVE",
            target_status="RESOLVED",
            actor_user_id=ACTOR_ID,
            actor_kind="agent",
            confidence=0.99,
            evidence_sufficient=True,
        )
    )
    assert decision.eligible is False
    assert decision.outcome == "REQUIRES_SUPERVISOR_REVIEW"
    assert decision.rule_code == "SENSITIVE_AUTO_CLOSE_FORBIDDEN"
    assert decision.queue == "SENSITIVE_REVIEW_QUEUE"
    assert decision.sensitive_protected is True


def test_b3_identity_hidden_case_blocked_even_at_high_confidence() -> None:
    """Identity-hiding case cannot be auto-resolved or closed regardless of confidence."""
    decision = evaluate_operational_eligibility(
        OperationalEligibilityRequest(
            grievance_id=GID,
            tracking_ref="LS-2026-IDH",
            category_policy=_cat(identity_hiding=True, auto_resolution_allowed=True),
            department_id=DEPT_A,
            jurisdiction_id=JUR_1,
            current_status="IN_PROGRESS",
            requested_action="AUTO_RESOLVE",
            target_status="RESOLVED",
            actor_user_id=ACTOR_ID,
            actor_kind="agent",
            confidence=0.98,
            evidence_sufficient=True,
        )
    )
    assert decision.eligible is False
    assert decision.outcome == "REQUIRES_SUPERVISOR_REVIEW"
    assert decision.rule_code == "IDENTITY_HIDING_AUTO_CLOSE_FORBIDDEN"
    assert decision.identity_hiding_protected is True

    allowed, supervisor_only, msg = _check_transition_policy(
        current_status="IN_PROGRESS",
        target_status="RESOLVED",
        actor_role="officer",
        auto_resolution_allowed=True,
        identity_hiding=True,
    )
    assert allowed is False
    assert supervisor_only is True
    assert msg and "Identity-hiding" in msg


def test_b3_uncertain_low_missing_confidence_and_insufficient_evidence() -> None:
    """Low confidence, missing confidence, and insufficient evidence route to review."""
    low = evaluate_operational_eligibility(
        OperationalEligibilityRequest(
            grievance_id=GID,
            tracking_ref="LS-2026-LOW",
            category_policy=_cat(),
            department_id=DEPT_A,
            jurisdiction_id=JUR_1,
            current_status="IN_PROGRESS",
            requested_action="AUTO_RESOLVE",
            target_status="RESOLVED",
            actor_user_id=ACTOR_ID,
            actor_kind="agent",
            confidence=0.55,
            confidence_threshold=0.70,
        )
    )
    assert low.eligible is False
    assert low.outcome == "UNCERTAIN_NEEDS_REVIEW"
    assert low.rule_code == "LOW_CONFIDENCE_REVIEW_REQUIRED"

    missing = evaluate_operational_eligibility(
        OperationalEligibilityRequest(
            grievance_id=GID,
            tracking_ref="LS-2026-NOC",
            category_policy=_cat(),
            department_id=DEPT_A,
            jurisdiction_id=JUR_1,
            current_status="IN_PROGRESS",
            requested_action="AUTO_RESOLVE",
            target_status="RESOLVED",
            actor_user_id=ACTOR_ID,
            actor_kind="agent",
            confidence=None,
        )
    )
    assert missing.rule_code == "MISSING_CONFIDENCE_REVIEW_REQUIRED"

    no_ev = evaluate_operational_eligibility(
        OperationalEligibilityRequest(
            grievance_id=GID,
            tracking_ref="LS-2026-NOE",
            category_policy=_cat(),
            department_id=DEPT_A,
            jurisdiction_id=JUR_1,
            current_status="IN_PROGRESS",
            requested_action="AUTO_RESOLVE",
            target_status="RESOLVED",
            actor_user_id=ACTOR_ID,
            actor_kind="agent",
            confidence=0.95,
            evidence_sufficient=False,
        )
    )
    assert no_ev.outcome == "UNCERTAIN_NEEDS_REVIEW"
    assert no_ev.rule_code == "INSUFFICIENT_EVIDENCE_REVIEW_REQUIRED"


def test_b3_out_of_scope_and_auto_reject_forbidden() -> None:
    """Missing category / dept mismatch -> OUT_OF_SCOPE; REJECT -> AUTO_REJECT_FORBIDDEN."""
    oos = evaluate_operational_eligibility(
        OperationalEligibilityRequest(
            grievance_id=GID,
            tracking_ref="LS-2026-OOS",
            category_policy=None,
            department_id=DEPT_A,
            jurisdiction_id=JUR_1,
            current_status="TRIAGE_PENDING",
            requested_action="ROUTE",
            target_status="ASSIGNED",
            actor_user_id=ACTOR_ID,
            actor_kind="agent",
        )
    )
    assert oos.eligible is False
    assert oos.outcome == "OUT_OF_SCOPE"
    assert oos.rule_code == "UNKNOWN_CATEGORY_OUT_OF_SCOPE"

    mismatch = evaluate_operational_eligibility(
        OperationalEligibilityRequest(
            grievance_id=GID,
            tracking_ref="LS-2026-MIS",
            category_policy=_cat(dept_id=DEPT_A),
            department_id=DEPT_B,
            jurisdiction_id=JUR_1,
            current_status="IN_PROGRESS",
            requested_action="STATUS_TRANSITION",
            target_status="RESOLVED",
            actor_user_id=ACTOR_ID,
            actor_kind="officer",
            actor_assignments=(_staff(dept_id=DEPT_B),),
        )
    )
    assert mismatch.outcome == "OUT_OF_SCOPE"
    assert mismatch.rule_code == "DEPARTMENT_POLICY_MISMATCH"

    rej = evaluate_operational_eligibility(
        OperationalEligibilityRequest(
            grievance_id=GID,
            tracking_ref="LS-2026-REJ",
            category_policy=_cat(),
            department_id=DEPT_A,
            jurisdiction_id=JUR_1,
            current_status="SUBMITTED",
            requested_action="REJECT",
            target_status="REJECTED",
            actor_user_id=ACTOR_ID,
            actor_kind="agent",
            confidence=0.99,
        )
    )
    assert rej.eligible is False
    assert rej.outcome == "DENIED"
    assert rej.rule_code == "AUTO_REJECT_FORBIDDEN"


def test_b3_authority_wrong_jurisdiction_invalid_transition_and_expired_role() -> None:
    """Authority, jurisdiction, transition graph, and expiry rules return explicit codes."""
    citizen = evaluate_operational_eligibility(
        OperationalEligibilityRequest(
            grievance_id=GID,
            tracking_ref="LS-2026-CIT",
            category_policy=_cat(),
            department_id=DEPT_A,
            jurisdiction_id=JUR_1,
            current_status="IN_PROGRESS",
            requested_action="STATUS_TRANSITION",
            target_status="RESOLVED",
            actor_user_id=ACTOR_ID,
            actor_kind="citizen",
        )
    )
    assert citizen.outcome == "DENIED"
    assert citizen.rule_code == "CITIZEN_MUTATION_FORBIDDEN"

    wrong_jur = evaluate_operational_eligibility(
        OperationalEligibilityRequest(
            grievance_id=GID,
            tracking_ref="LS-2026-JUR",
            category_policy=_cat(),
            department_id=DEPT_A,
            jurisdiction_id=JUR_2,
            current_status="ASSIGNED",
            requested_action="STATUS_TRANSITION",
            target_status="IN_PROGRESS",
            actor_user_id=ACTOR_ID,
            actor_kind="officer",
            actor_assignments=(_staff(jur_id=JUR_1),),
        )
    )
    assert wrong_jur.outcome == "DENIED"
    assert wrong_jur.rule_code == "WRONG_JURISDICTION"

    bad_trans = evaluate_operational_eligibility(
        OperationalEligibilityRequest(
            grievance_id=GID,
            tracking_ref="LS-2026-TRN",
            category_policy=_cat(),
            department_id=DEPT_A,
            jurisdiction_id=JUR_1,
            current_status="SUBMITTED",
            requested_action="STATUS_TRANSITION",
            target_status="CLOSED",
            actor_user_id=ACTOR_ID,
            actor_kind="supervisor",
            actor_assignments=(_staff(role="supervisor", jur_id=None),),
        )
    )
    assert bad_trans.outcome == "DENIED"
    assert bad_trans.rule_code == "INVALID_STATUS_TRANSITION"

    expired = evaluate_operational_eligibility(
        OperationalEligibilityRequest(
            grievance_id=GID,
            tracking_ref="LS-2026-EXP",
            category_policy=_cat(),
            department_id=DEPT_A,
            jurisdiction_id=JUR_1,
            current_status="ASSIGNED",
            requested_action="STATUS_TRANSITION",
            target_status="IN_PROGRESS",
            actor_user_id=ACTOR_ID,
            actor_kind="officer",
            actor_assignments=(_staff(expires_at=datetime.now(UTC) - timedelta(hours=1)),),
        )
    )
    assert expired.outcome == "DENIED"
    assert expired.rule_code == "ROLE_EXPIRED"

    # P6 resolve_actor_tier also ignores expired rows.
    class _ExpCur:
        def __enter__(self) -> _ExpCur:
            return self

        def __exit__(self, *_a: object) -> None:
            return None

        def execute(self, _sql: str, _p: object = None) -> None:
            return None

        def fetchall(self) -> list[tuple[object, ...]]:
            return [("supervisor", datetime.now(UTC) - timedelta(days=1))]

    class _ExpConn:
        def cursor(self) -> _ExpCur:
            return _ExpCur()

    assert resolve_actor_tier(_ExpConn(), ACTOR_ID) == "citizen"  # type: ignore[arg-type]


class _B4FakeCursor:
    def __init__(self, store: _B4Store) -> None:
        self._store = store
        self._rows: list[tuple[Any, ...]] = []
        self._one: tuple[Any, ...] | None = None

    def __enter__(self) -> _B4FakeCursor:
        return self

    def __exit__(self, *_a: object) -> None:
        return None

    def execute(self, sql: str, params: Any = None) -> None:
        self._store.executed.append((sql, params))
        norm = " ".join(sql.split())
        if norm.startswith(("SAVEPOINT", "RELEASE SAVEPOINT", "ROLLBACK TO SAVEPOINT")):
            return
        if "FROM app.operational_action_receipts" in norm:
            op_id = params[0]
            rec = self._store.receipts.get(op_id)
            self._one = (rec["payload"], rec["digest"]) if rec else None
            self._rows = [self._one] if self._one else []
        elif "INSERT INTO app.operational_action_receipts" in norm:
            import json

            op_id = params[0]
            self._store.receipts[op_id] = {
                "payload": json.loads(params[8]),
                "digest": params[6],
            }
        elif "INSERT INTO app.operational_policy_decisions" in norm:
            self._store.policy_logs.append(params)
        elif "FROM app.staff_assignments" in norm:
            self._rows = list(self._store.staff_rows)
            self._one = self._rows[0] if self._rows else None
        elif "FROM app.category_master" in norm:
            self._one = self._store.cat_row
        elif "FROM app.grievances g" in norm:
            g = self._store.grievance
            self._one = (
                g["id"],
                g["tracking_ref"],
                g["category_id"],
                g["department_id"],
                g["jurisdiction_id"],
                g["status"],
                g["version"],
                g["is_sensitive"],
                g["identity_hiding"],
                g["assigned_officer_id"],
            )
            if "g.resolved_at" in norm:
                self._one = (
                    g["id"],
                    g["tracking_ref"],
                    g["status"],
                    g["version"],
                    g["auto_resolution_allowed"],
                    None,
                    None,
                    g["department_id"],
                    g["jurisdiction_id"],
                    g["is_sensitive"],
                    g["identity_hiding"],
                )
        elif "UPDATE app.grievances" in norm:
            self._store.grievance["status"] = params[0]
            self._store.grievance["version"] = int(self._store.grievance["version"]) + 1
            self._store.status_updates += 1
            self._one = (self._store.grievance["version"], datetime.now(UTC))
        elif "INSERT INTO app.grievance_status_history" in norm:
            self._one = (uuid.uuid4(),)
        elif "app.append_audit_event" in norm:
            self._store.audit_calls.append(params)
            self._one = (uuid.uuid4(),)
        else:
            self._one = None
            self._rows = []

    def fetchone(self) -> tuple[Any, ...] | None:
        return self._one

    def fetchall(self) -> list[tuple[Any, ...]]:
        return self._rows


class _B4Store:
    def __init__(self, *, sensitive: bool = False, auto_res: bool = True) -> None:
        self.grievance: dict[str, Any] = {
            "id": GID,
            "tracking_ref": "LS-2026-B401",
            "category_id": "CAT-ROUTINE",
            "department_id": DEPT_A,
            "jurisdiction_id": JUR_1,
            "status": "IN_PROGRESS",
            "version": 2,
            "is_sensitive": sensitive,
            "identity_hiding": False,
            "auto_resolution_allowed": auto_res,
            "assigned_officer_id": OTHER_ID,
        }
        self.cat_row = (
            "CAT-ROUTINE",
            "Roads",
            DEPT_A,
            3,
            sensitive,
            False,
            "MEDIUM",
            auto_res,
            "Category policy note",
        )
        self.staff_rows = [("officer", DEPT_A, JUR_1)]
        self.receipts: dict[str, dict[str, Any]] = {}
        self.policy_logs: list[Any] = []
        self.audit_calls: list[Any] = []
        self.executed: list[tuple[str, Any]] = []
        self.status_updates = 0

    @contextmanager
    def rls(self, _uid: uuid.UUID, settings: Settings | None = None) -> Iterator[_B4Store]:
        yield self

    def cursor(self) -> _B4FakeCursor:
        return _B4FakeCursor(self)

    def execute(self, sql: str, params: Any = None) -> _B4FakeCursor:
        cur = self.cursor()
        cur.execute(sql, params)
        return cur

    @contextmanager
    def transaction(self) -> Iterator[None]:
        yield


def test_b4_stale_version_digest_mismatch_and_idempotent_replay() -> None:
    """B4 rejects stale version & tampered digest (409), and replays operation_id cleanly."""
    store = _B4Store(sensitive=False, auto_res=True)
    actor = AuthenticatedCitizen(user_id=ACTOR_ID, email="agent@loksuno.local")
    settings = Settings(
        app_env="test",
        supabase_url="https://example.supabase.co",
        supabase_project_ref="example",
    )

    # Stale expected_version -> 409
    with patch("app.features.status_transitions.policy_engine.open_rls_transaction", store.rls):
        with pytest.raises(HTTPException) as stale_exc:
            execute_proposed_operational_action(
                actor,
                "LS-2026-B401",
                ProposedOperationalActionRequest(
                    operation_id="op-stale-001",
                    action="AUTO_RESOLVE",
                    target_status="RESOLVED",
                    expected_version=1,
                    confidence=0.95,
                ),
                settings,
            )
        assert stale_exc.value.status_code == 409

        # Tampered digest -> 409
        with pytest.raises(HTTPException) as dig_exc:
            execute_proposed_operational_action(
                actor,
                "LS-2026-B401",
                ProposedOperationalActionRequest(
                    operation_id="op-bad-dig-001",
                    action="AUTO_RESOLVE",
                    target_status="RESOLVED",
                    expected_version=2,
                    action_digest="0" * 64,
                    confidence=0.95,
                ),
                settings,
            )
        assert dig_exc.value.status_code == 409

        # Valid digest -> executes once through O3
        valid_digest = compute_operational_action_digest(
            grievance_id=GID,
            action="AUTO_RESOLVE",
            target_status="RESOLVED",
            expected_version=2,
            reason_code="ROUTINE_VERIFIED",
            safe_note="Completed routine repair.",
        )
        req = ProposedOperationalActionRequest(
            operation_id="op-routine-001",
            trace_id="trace-xyz-01",
            action="AUTO_RESOLVE",
            target_status="RESOLVED",
            expected_version=2,
            action_digest=valid_digest,
            reason_code="ROUTINE_VERIFIED",
            safe_note="Completed routine repair.",
            confidence=0.93,
            evidence_sufficient=True,
        )
        first = execute_proposed_operational_action(actor, "LS-2026-B401", req, settings)
        assert first.executed is True
        assert first.replayed is False
        assert first.to_status == "RESOLVED"
        assert store.status_updates == 1

        # Replay returns original outcome with zero extra status updates
        second = execute_proposed_operational_action(actor, "LS-2026-B401", req, settings)
        assert second.replayed is True
        assert second.executed is True
        assert second.status_history_id == first.status_history_id
        assert store.status_updates == 1

        # Reusing same operation_id against a different grievance is rejected (409)
        with pytest.raises(HTTPException) as xcase_exc:
            execute_proposed_operational_action(actor, "LS-2026-OTHER", req, settings)
        assert xcase_exc.value.status_code == 409


def test_b4_sensitive_blocked_and_http_eligibility_endpoint() -> None:
    """B4 blocks sensitive high-confidence AI action and records DENIED receipt + audit."""
    store = _B4Store(sensitive=True, auto_res=False)
    actor = AuthenticatedCitizen(user_id=ACTOR_ID, email="agent@loksuno.local")
    settings = Settings(
        app_env="test",
        supabase_url="https://example.supabase.co",
        supabase_project_ref="example",
    )

    with patch("app.features.status_transitions.policy_engine.open_rls_transaction", store.rls):
        res = execute_proposed_operational_action(
            actor,
            "LS-2026-B401",
            ProposedOperationalActionRequest(
                operation_id="op-sens-001",
                trace_id="trace-sens-01",
                action="AUTO_RESOLVE",
                target_status="RESOLVED",
                expected_version=2,
                confidence=0.99,
            ),
            settings,
        )
    assert res.executed is False
    assert res.outcome == "REQUIRES_SUPERVISOR_REVIEW"
    assert res.rule_code == "SENSITIVE_AUTO_CLOSE_FORBIDDEN"
    assert store.status_updates == 0
    assert len(store.audit_calls) == 1

    app = create_app(settings)
    app.dependency_overrides[get_current_citizen] = lambda: actor
    client = TestClient(app)
    with patch("app.features.status_transitions.policy_engine.open_rls_transaction", store.rls):
        http_res = client.post(
            "/api/v1/officer/grievances/LS-2026-B401/eligibility",
            json={
                "requested_action": "AUTO_RESOLVE",
                "target_status": "RESOLVED",
                "actor_kind": "agent",
                "confidence": 0.99,
            },
        )
    assert http_res.status_code == 200
    assert http_res.json()["rule_code"] == "SENSITIVE_AUTO_CLOSE_FORBIDDEN"
