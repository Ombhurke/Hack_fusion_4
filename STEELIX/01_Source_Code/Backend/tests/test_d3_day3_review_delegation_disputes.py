"""D3 Day 3 tests: Self-review denial, field delegation, safe queue, B5 evidence & migration."""

from __future__ import annotations

import uuid
from collections.abc import Iterator
from contextlib import contextmanager
from datetime import UTC, datetime
from pathlib import Path
from typing import Any
from unittest.mock import patch

import pytest
from fastapi import HTTPException

from app.core.auth import AuthenticatedCitizen
from app.core.config import Settings
from app.features.assignments.schemas import FieldDelegationRequest, SafeQueueFallbackRequest
from app.features.assignments.service import assign_to_safe_queue, delegate_field_task
from app.features.notifications.service import (
    emit_operational_notification_in_tx,
    sanitize_operational_message,
)
from app.features.status_transitions.policy_engine import (
    OperationalEligibilityRequest,
    evaluate_operational_eligibility,
)
from app.services.lifecycle_evidence_service import authorize_scoped_lifecycle_evidence_refs

DEPT_A = uuid.UUID("00000000-0000-4000-8000-00000000d001")
JUR_1 = uuid.UUID("00000000-0000-4000-8000-00000000a001")
ADMIN_ID = uuid.UUID("00000000-0000-4000-8000-000000000301")
SUPERVISOR = ADMIN_ID
OFFICER_A = uuid.UUID("00000000-0000-4000-8000-000000000201")
CITIZEN_A = uuid.UUID("00000000-0000-4000-8000-000000000101")
CITIZEN_B = uuid.UUID("00000000-0000-4000-8000-000000000102")
GID = uuid.UUID("00000000-0000-4000-8000-000000009001")


def _settings() -> Settings:
    return Settings(
        app_env="test",
        supabase_url="https://example.supabase.co",
        supabase_project_ref="example",
    )


def test_day3_self_review_denied_and_supervisor_role_removed() -> None:
    """Authorized officers/admins cannot self-review; deprecated supervisor role denied."""
    import importlib

    with pytest.raises(ModuleNotFoundError):
        importlib.import_module("app.features.supervisor_review.service")

    from app.features.status_transitions.policy_engine import (
        CategoryPolicySnapshot,
        StaffAuthoritySnapshot,
    )

    cat = CategoryPolicySnapshot(
        category_id="C003",
        category_name="Water",
        responsible_department_id=DEPT_A,
        sla_days=3,
        sensitive=False,
        identity_hiding=False,
        default_priority="MEDIUM",
        auto_resolution_allowed=False,
    )
    decision = evaluate_operational_eligibility(
        OperationalEligibilityRequest(
            grievance_id=GID,
            tracking_ref="LS-2026-SELF1",
            category_policy=cat,
            department_id=DEPT_A,
            jurisdiction_id=JUR_1,
            current_status="RESOLUTION_PENDING_REVIEW",
            requested_action="APPROVE_RESOLUTION",
            target_status="RESOLVED",
            actor_user_id=OFFICER_A,
            actor_kind="officer",
            actor_assignments=(
                StaffAuthoritySnapshot(
                    user_id=OFFICER_A, role="officer", department_id=DEPT_A, jurisdiction_id=JUR_1
                ),
            ),
            assigned_officer_id=OFFICER_A,
        )
    )
    assert decision.eligible is False
    assert decision.rule_code == "SELF_REVIEW_FORBIDDEN"


def test_day3_field_delegation_valid_and_unavailable_safe_queue_fallback() -> None:
    """Valid delegation assigns officer; unavailable officer falls back safely preserving SLA."""
    sla_due = datetime(2026, 12, 29, 12, 0, tzinfo=UTC)

    class _DelStore:
        _d3_ops_strict = True

        def __init__(self, target_avail: str, caller_role: str = "admin") -> None:
            self.target_avail = target_avail
            self.caller_role = caller_role
            self.assigned: uuid.UUID | None = OFFICER_A
            self.sla_due_at = sla_due
            self.delegations: list[Any] = []
            self.notifs: list[str] = []
            self.receipts: dict[str, dict[str, Any]] = {}

        def cursor(self) -> Any:
            store = self

            class _C:
                def __init__(self) -> None:
                    self._one: Any = None
                    self._rows: Any = []

                def __enter__(self) -> _C:
                    return self

                def __exit__(self, *_a: object) -> None:
                    return None

                def execute(self, sql: str, params: Any = None) -> None:
                    norm = " ".join(sql.split())
                    if norm.startswith(("SAVEPOINT", "RELEASE", "ROLLBACK")):
                        return
                    if "FROM app.operational_action_receipts" in norm:
                        rec = store.receipts.get(params[0])
                        self._one = (rec,) if rec is not None else None
                    elif "INSERT INTO app.operational_action_receipts" in norm:
                        import json

                        store.receipts[params[0]] = json.loads(params[5])
                    elif "FROM app.grievances g" in norm:
                        self._one = (
                            GID,
                            "LS-2026-DEL1",
                            DEPT_A,
                            JUR_1,
                            "ASSIGNED",
                            2,
                            store.sla_due_at,
                        )
                    elif "WHERE user_id = %s AND is_active = true" in norm:
                        self._rows = [(store.caller_role, DEPT_A, None)]
                    elif "FROM app.staff_assignments WHERE user_id = %s" in norm:
                        self._rows = [("officer", DEPT_A, JUR_1, True, None, store.target_avail)]
                    elif "UPDATE app.grievances SET assigned_officer_id =" in norm:
                        store.assigned = params[0] if len(params) == 3 else None
                        assert "sla_due_at" not in norm
                    elif "INSERT INTO app.field_delegations" in norm:
                        store.delegations.append(params)
                    elif "INSERT INTO app.notifications" in norm:
                        store.notifs.append(params[5])
                        self._one = (uuid.uuid4(),)
                    elif "app.append_audit_event" in norm:
                        self._one = (uuid.uuid4(),)
                    elif "INSERT INTO app.grievance_assignments" in norm:
                        self._one = (uuid.uuid4(),)

                def fetchone(self) -> Any:
                    return self._one

                def fetchall(self) -> Any:
                    return self._rows

            return _C()

        def execute(self, sql: str, params: Any = None) -> Any:
            cur = self.cursor()
            cur.execute(sql, params)
            return cur

        @contextmanager
        def transaction(self) -> Iterator[None]:
            yield

        @contextmanager
        def rls(self, _uid: uuid.UUID, settings: Settings | None = None) -> Iterator[_DelStore]:
            yield self

    actor = AuthenticatedCitizen(user_id=SUPERVISOR, email="sup@nanded.gov.in")

    # 1. Valid delegation
    ok_store = _DelStore(target_avail="AVAILABLE")
    with patch("app.features.assignments.service.open_rls_transaction", ok_store.rls):
        ok_res = delegate_field_task(
            actor,
            "LS-2026-DEL1",
            FieldDelegationRequest(
                target_officer_id=OFFICER_A,
                delegation_scope="ONSITE_VERIFICATION",
                rationale="Inspect valve repair onsite.",
            ),
            _settings(),
        )
    assert ok_res.outcome == "DELEGATED"
    assert ok_res.target_officer_id == OFFICER_A
    assert ok_res.sla_due_at_snapshot == sla_due
    assert ok_res.sla_due_at_preserved is True
    assert len(ok_store.notifs) == 1

    # 2. Unavailable officer -> safe queue fallback preserving SLA
    fb_store = _DelStore(target_avail="ON_LEAVE")
    with patch("app.features.assignments.service.open_rls_transaction", fb_store.rls):
        fb_res = delegate_field_task(
            actor,
            "LS-2026-DEL1",
            FieldDelegationRequest(
                target_officer_id=OFFICER_A,
                delegation_scope="FIELD_INSPECTION",
                rationale="Assign to onsite inspector.",
                fallback_to_safe_queue=True,
            ),
            _settings(),
        )
    assert fb_res.outcome == "SAFE_QUEUE_FALLBACK"
    assert fb_res.queue_name == "UNASSIGNED_SAFE_QUEUE"
    assert fb_res.sla_due_at_snapshot == sla_due
    assert fb_store.assigned is None
    assert fb_store.sla_due_at == sla_due

    # 3. Citizens and removed 'supervisor' role are denied field delegation (403);
    #    officers and admins are authorized.
    for denied_role in ("citizen", "supervisor"):
        denied_store = _DelStore(target_avail="AVAILABLE", caller_role=denied_role)
        with patch("app.features.assignments.service.open_rls_transaction", denied_store.rls):
            with pytest.raises(HTTPException) as exc:
                delegate_field_task(
                    AuthenticatedCitizen(user_id=OFFICER_A, email="denied@nanded.gov.in"),
                    "LS-2026-DEL1",
                    FieldDelegationRequest(
                        target_officer_id=OFFICER_A,
                        delegation_scope="FOLLOW_UP",
                        rationale="Unauthorized attempt.",
                    ),
                    _settings(),
                )
        assert exc.value.status_code == 403

    # 4. Safe queue endpoint preserves SLA and replays idempotently
    sq_store = _DelStore(target_avail="AVAILABLE")
    with patch("app.features.assignments.service.open_rls_transaction", sq_store.rls):
        sq_req = SafeQueueFallbackRequest(
            reason="No officer available during holiday shift.",
            queue_name="UNASSIGNED_SAFE_QUEUE",
            idempotency_key="idem-safeq-001",
        )
        sq_res = assign_to_safe_queue(actor, "LS-2026-DEL1", sq_req, _settings())
        sq_replay = assign_to_safe_queue(actor, "LS-2026-DEL1", sq_req, _settings())
    assert sq_res.sla_due_at_preserved is True
    assert sq_res.replayed is False
    assert sq_replay.replayed is True
    assert sq_store.assigned is None
    assert len(sq_store.notifs) == 1


def test_day3_b5_evidence_auth_and_pii_safe_idempotent_notifications() -> None:
    """B5 denies staged dispute drafts to staff & pending proof to citizens; notif scrubs PII."""
    ev_staged = uuid.uuid4()
    ev_pending_res = uuid.uuid4()
    now = datetime.now(UTC)

    def _row(
        ev_id: uuid.UUID, purpose: str, vis: str, state: str, uploader: uuid.UUID
    ) -> tuple[Any, ...]:
        return (
            ev_id,
            GID,
            purpose,
            None,
            None,
            uploader,
            "citizen" if purpose == "DISPUTE_EVIDENCE" else "officer",
            "proof.jpg",
            "image/jpeg",
            "image",
            2048,
            "a" * 64,
            True,
            True,
            800,
            600,
            vis,
            state,
            now,
            None,
        )

    class _EvConn:
        _supports_lifecycle_evidence = True

        def __init__(self, rows: list[tuple[Any, ...]]) -> None:
            self._rows = rows

        def execute(self, sql: str, _params: Any = None) -> Any:
            class _R:
                def __init__(self, rows: list[tuple[Any, ...]]) -> None:
                    self._rows = rows

                def fetchone(self) -> Any:
                    if "to_regclass" in sql:
                        return (True,)
                    if "FROM app.grievances g" in sql:
                        return (GID, "LS-2026-EV1", "RESOLVED")
                    return self._rows[0] if self._rows else None

                def fetchall(self) -> list[tuple[Any, ...]]:
                    return self._rows

            return _R(self._rows)

    @contextmanager
    def _staff_ev_rls(_uid: uuid.UUID, settings: Settings | None = None) -> Iterator[_EvConn]:
        yield _EvConn(
            [_row(ev_staged, "DISPUTE_EVIDENCE", "CITIZEN_OWNER_STAGED", "STAGED", CITIZEN_A)]
        )

    with (
        patch(
            "app.services.lifecycle_evidence_service._authorize_officer_grievance",
            return_value=(GID, "t", "s", "officer"),
        ),
        patch("app.services.lifecycle_evidence_service.open_rls_transaction", _staff_ev_rls),
    ):
        with pytest.raises(HTTPException) as staff_exc:
            authorize_scoped_lifecycle_evidence_refs(
                actor=AuthenticatedCitizen(user_id=OFFICER_A, email="off@nanded.gov.in"),
                ref_or_id="LS-2026-EV1",
                evidence_ids=[ev_staged],
                settings=_settings(),
                review_context="staff_review",
            )
    assert staff_exc.value.status_code == 403

    @contextmanager
    def _cit_ev_rls(_uid: uuid.UUID, settings: Settings | None = None) -> Iterator[_EvConn]:
        yield _EvConn(
            [_row(ev_pending_res, "RESOLUTION_EVIDENCE", "STAFF_ONLY_STAGED", "STAGED", OFFICER_A)]
        )

    with patch("app.services.lifecycle_evidence_service.open_rls_transaction", _cit_ev_rls):
        with pytest.raises(HTTPException) as cit_exc:
            authorize_scoped_lifecycle_evidence_refs(
                actor=AuthenticatedCitizen(user_id=CITIZEN_A, email="cit@example.org"),
                ref_or_id="LS-2026-EV1",
                evidence_ids=[ev_pending_res],
                settings=_settings(),
                review_context="citizen_self",
            )
    assert cit_exc.value.status_code == 403

    # Notification sanitizer scrubs email, phone, Aadhaar-length ID & bearer tokens.
    clean = sanitize_operational_message(
        "Notify user@example.org phone 9876543210 id 123456789012 "
        "token Bearer abcdefghijklmnopqrstuvwx"
    )
    assert "user@example.org" not in clean
    assert "9876543210" not in clean
    assert "123456789012" not in clean
    assert "[redacted-email]" in clean
    assert "[redacted-phone]" in clean
    assert "[redacted-id]" in clean

    # Idempotent notification helper skips duplicate insert cleanly.
    keys: set[str] = set()

    class _NCur:
        def __init__(self) -> None:
            self._one: Any = None

        def __enter__(self) -> _NCur:
            return self

        def __exit__(self, *_a: object) -> None:
            return None

        def execute(self, sql: str, params: Any = None) -> None:
            if sql.strip().startswith(("SAVEPOINT", "RELEASE", "ROLLBACK")):
                return
            if "INSERT INTO app.notifications" in sql:
                if params[5] in keys:
                    self._one = None
                else:
                    keys.add(params[5])
                    self._one = (uuid.uuid4(),)
            else:
                self._one = (uuid.uuid4(),)

        def fetchone(self) -> Any:
            return self._one

    class _NConn:
        def cursor(self) -> _NCur:
            return _NCur()

    n_conn = _NConn()
    _, existed1, mode1 = emit_operational_notification_in_tx(
        n_conn,  # type: ignore[arg-type]
        recipient_user_id=OFFICER_A,
        grievance_id=GID,
        notification_type="SLA_WARNING",
        template_key="ops.sla.warning",
        safe_message="SLA warning for LS-2026-EV1",
        idempotency_key="notif-dedup-001",
    )
    _, existed2, _ = emit_operational_notification_in_tx(
        n_conn,  # type: ignore[arg-type]
        recipient_user_id=OFFICER_A,
        grievance_id=GID,
        notification_type="SLA_WARNING",
        template_key="ops.sla.warning",
        safe_message="SLA warning for LS-2026-EV1",
        idempotency_key="notif-dedup-001",
    )
    assert mode1 == "persisted"
    assert existed1 is False
    assert existed2 is True
    assert len(keys) == 1


def test_day3_d3_additive_migration_contains_required_guards() -> None:
    """Verify additive D3 SQL migration enforces expiry, single owner, RLS & idempotency."""
    sql_path = (
        Path(__file__).resolve().parents[2]
        / "supabase"
        / "migrations"
        / "20261221000100_d3_operations_authority_sla_and_idempotency.sql"
    )
    sql = sql_path.read_text(encoding="utf-8")
    for token in [
        "ADD COLUMN IF NOT EXISTS expires_at",
        "ADD COLUMN IF NOT EXISTS availability_status",
        "uq_grievance_single_active_assignment",
        "CREATE TABLE IF NOT EXISTS app.operational_action_receipts",
        "CREATE TABLE IF NOT EXISTS app.field_delegations",
        "CREATE TABLE IF NOT EXISTS app.operational_policy_decisions",
        "FORCE ROW LEVEL SECURITY",
        "REVOKE ALL ON TABLE app.operational_action_receipts FROM PUBLIC",
    ]:
        assert token in sql, f"Missing D3 migration guard: {token}"
