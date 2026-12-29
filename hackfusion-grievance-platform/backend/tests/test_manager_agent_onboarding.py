"""Offline regression tests for Manager Agent, V4 Employee Onboarding & Olostep Guardrails.

Zero hosted writes, zero real sends/calls, zero paid Olostep requests, zero mass LLM calls.
"""

from __future__ import annotations

import asyncio
import json
import threading
import uuid
from contextlib import contextmanager
from datetime import UTC, datetime, timedelta
from pathlib import Path
from typing import Any

import httpx
import pytest
from fastapi import HTTPException

from app.core.auth import AuthenticatedCitizen
from app.core.config import Settings
from app.features.department_ai.agent_runtime import build_pinned_system_prompt
from app.features.department_ai.catalog import TOOL_CATALOG
from app.features.department_ai.model_client import ModelRuntimeError, ModelTurnResponse
from app.features.department_ai.operations_schemas import RetryJobRequest
from app.features.department_ai.schemas import (
    CategoryPolicySummary,
    DepartmentAgentRecord,
    DepartmentAgentRevisionRecord,
    DepartmentReferenceOption,
    JurisdictionReferenceOption,
    PublishEmployeeResponse,
)
from app.features.operations_intelligence import employee_onboarding as ob
from app.features.operations_intelligence import manager_agent as ma
from app.features.operations_intelligence import repository as ops_repo
from app.features.operations_intelligence.detection import Row, Snapshot, detect
from app.features.public_info.durable_repo import DurablePolicyMonitorRepository
from app.features.public_info.olostep_source import OlostepClient, OlostepError
from app.features.versioned_policy.evaluator import load_policy_snapshot


def _admin_actor() -> AuthenticatedCitizen:
    return AuthenticatedCitizen(
        user_id=uuid.UUID("aaaaaaaa-aaaa-aaaa-aaaa-aaaaaaaaaaaa"),
        email="platform-admin@example.test",
    )


def _officer_actor() -> AuthenticatedCitizen:
    return AuthenticatedCitizen(
        user_id=uuid.UUID("bbbbbbbb-bbbb-bbbb-bbbb-bbbbbbbbbbbb"),
        email="dept-officer@example.test",
    )


def _settings() -> Settings:
    return Settings(
        _env_file=None,
        app_env="test",
        llm_provider="google_gemini",
        llm_model="gemini-2.5-flash",
    )


def _make_v4_bundle(
    *,
    snapshot_id: str = "snap-v4-test",
    existing: dict[uuid.UUID, ob.ExistingEmployeeState] | None = None,
) -> ob.OnboardingReferenceBundle:
    snap = load_policy_snapshot("V4")
    depts: list[DepartmentReferenceOption] = []
    dept_ids: dict[str, uuid.UUID] = {}
    for code in sorted(snap.departments):
        d = snap.departments[code]
        uid = uuid.uuid5(uuid.NAMESPACE_DNS, f"loksuno.dept.{code}")
        dept_ids[code] = uid
        depts.append(
            DepartmentReferenceOption(
                id=uid,
                source_department_id=code,
                department_name=str(d["department_name"]),
                service_scope=str(d.get("service_scope") or "Civic services"),
                jurisdiction_type=str(d.get("jurisdiction_type") or "DISTRICT"),
                is_exempt_24x7=bool(d.get("is_exempt_24x7", False)),
            )
        )
    jur_ids: dict[str, uuid.UUID] = {}
    jurs: list[JurisdictionReferenceOption] = []
    for tname in sorted({r.taluka for r in snap.local_rules.values()}):
        jid = uuid.uuid5(uuid.NAMESPACE_DNS, f"loksuno.taluka.{tname}")
        jur_ids[tname] = jid
        jurs.append(
            JurisdictionReferenceOption(
                id=jid,
                jurisdiction_code=f"MH-ND-{tname[:4].upper()}",
                name=tname,
                jurisdiction_level="TALUKA",
            )
        )
    cats = [
        CategoryPolicySummary(
            category_id=c.category_id,
            category_name=c.category,
            responsible_department_id=dept_ids[c.responsible_department_id],
            sensitive=bool(c.sensitive),
            auto_resolution_allowed=bool(c.auto_resolution_allowed),
        )
        for c in sorted(snap.categories.values(), key=lambda x: x.category_id)
    ]
    sla_by_cat = {c.category_id: int(c.sla_days) for c in snap.categories.values()}
    id_hide = frozenset(c.category_id for c in snap.categories.values() if c.identity_hiding)
    local_rules = [
        ob.LocalRuleRef(
            category_id=r.category_id,
            taluka_name=r.taluka,
            jurisdiction_id=jur_ids.get(r.taluka),
            department_id=dept_ids[r.department_id],
            source_department_id=r.department_id,
            sla_days=int(r.sla_days),
            require_review=bool(r.require_review),
            policy_version=snap.version_tag,
        )
        for r in snap.local_rules.values()
    ]
    return ob.OnboardingReferenceBundle(
        policy_snapshot_id=snapshot_id,
        policy_version=snap.version_tag,
        departments=depts,
        jurisdictions=jurs,
        categories=cats,
        local_rules=local_rules,
        existing_employees=existing or {},
        default_provider="google_gemini",
        default_model="gemini-2.5-flash",
        sla_days_by_category=sla_by_cat,
        identity_hiding_category_ids=id_hide,
        data_source="fixture",
    )


def _state_from_preview_entry(
    entry: dict[str, Any], *, draft_version: int = 1, rev: int = 1
) -> ob.ExistingEmployeeState:
    draft = entry["draft"]
    return ob.ExistingEmployeeState(
        department_id=uuid.UUID(entry["department_id"]),
        agent_id=uuid.uuid4(),
        employee_name=draft["employee_name"],
        status="active",
        draft_version=draft_version,
        published_revision_id=uuid.uuid4(),
        published_revision_number=rev,
        model_provider=draft["model_provider"],
        model_name=draft["model_name"],
        instructions=draft["instructions"],
        operational_limits=dict(draft["operational_limits"]),
        tool_names=tuple(sorted(g["tool_name"] for g in draft["tool_grants"])),
        enabled_capabilities=tuple(sorted(draft["enabled_capabilities"])),
    )


def test_zero_employees_generates_28_valid_v4_proposals_and_noop_after_publish() -> None:
    bundle = _make_v4_bundle()
    preview = ob.build_onboarding_preview_from_bundle(bundle)

    assert preview["dry_run"] is True
    assert preview["auto_publish"] is False
    assert preview["policy_version"] == "V4"
    assert preview["department_count"] == 28
    assert preview["summary"] == {"create": 28, "diff": 0, "noop": 0, "invalid": 0}

    # Every tool grant must be a real registered catalog tool (no fake case.history/memory.recall).
    for entry in preview["departments"]:
        assert entry["validation_valid"] is True
        assert entry["template_bound"] is False
        for g in entry["draft"]["tool_grants"]:
            assert g["tool_name"] in TOOL_CATALOG
        assert entry["draft"]["escalation_policy"]["allow_auto_close_sensitive"] is False
        assert entry["draft"]["escalation_policy"]["allow_auto_reject"] is False

    # D001 must reflect V4 local rules (including C001@Degloor/Kandhar/Mudkhed).
    d001 = next(e for e in preview["departments"] if e["source_department_id"] == "D001")
    assert d001["local_rule_override_count"] > 0
    assert "C001@Degloor" in d001["draft"]["instructions"]

    # After publishing all 28 employees, re-running preview produces 28 NOOP (idempotent).
    existing = {
        uuid.UUID(e["department_id"]): _state_from_preview_entry(e)
        for e in preview["departments"]
    }
    after = ob.build_onboarding_preview_from_bundle(_make_v4_bundle(existing=existing))
    assert after["summary"] == {"create": 0, "diff": 0, "noop": 28, "invalid": 0}

    # Published instructions are consumed cleanly by agent_runtime prompt builder.
    snap_dict = {
        "employee_name": d001["draft"]["employee_name"],
        "department_name": d001["department_name"],
        "source_department_id": "D001",
        "purpose": d001["draft"]["purpose"],
        "instructions": d001["draft"]["instructions"],
        "scope_mode": "department_all",
        "resolved_jurisdictions": [],
    }
    prompt = build_pinned_system_prompt(snap_dict, permitted_tools=[])
    assert d001["draft"]["instructions"][:80] in prompt


def test_existing_employee_diff_preserves_and_stale_or_unauthorized_rejected(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    events: list[dict[str, Any]] = []
    seq = 0
    current_bundle = _make_v4_bundle(snapshot_id="snap-v4-old")

    class _FakeConn:
        def execute(self, sql: str, params: tuple[Any, ...] = ()) -> Any:
            return self

        def fetchone(self) -> Any:
            return None

        def fetchall(self) -> list[Any]:
            return []

    @contextmanager
    def _fake_tx(_settings: Settings, actor_user_id: uuid.UUID | None = None):
        yield _FakeConn()

    def _fake_append(
        _conn: Any, event_type: str, corr: uuid.UUID, payload: dict[str, Any], **_kw: Any
    ):
        nonlocal seq
        seq += 1
        events.append(
            {
                "seq_id": seq,
                "event_type": event_type,
                "correlation_id": corr,
                "occurred_at": datetime.now(UTC),
                "actor_kind": "admin",
                "safe_payload": payload,
            }
        )
        return datetime.now(UTC)

    def _fake_load(_conn: Any, prefix: str, *, correlation_id: uuid.UUID | None = None):
        return [
            e
            for e in events
            if e["event_type"].startswith(f"manager.{prefix}.")
            and (correlation_id is None or e["correlation_id"] == correlation_id)
        ]

    monkeypatch.setattr(ob, "open_backend_service_transaction", _fake_tx)
    monkeypatch.setattr(ob, "load_db_onboarding_bundle", lambda _c, _s: current_bundle)
    monkeypatch.setattr(ob, "record_audit_event", lambda *_a, **_kw: uuid.uuid4())
    monkeypatch.setattr(ops_repo, "lock_ledger", lambda _c: None)
    monkeypatch.setattr(ops_repo, "append_manager_event", _fake_append)
    monkeypatch.setattr(ops_repo, "load_manager_events", _fake_load)

    # Unauthorized officer denied
    monkeypatch.setattr(
        ops_repo,
        "resolve_scope",
        lambda _a, _s: ops_repo.Scope(
            is_platform_admin=False,
            is_department_admin=False,
            department_ids=(),
            grievance_ids=(),
        ),
    )
    with pytest.raises(HTTPException) as exc_403:
        ob.propose_onboarding(_officer_actor(), _settings())
    assert exc_403.value.status_code == 403

    # Platform admin without officer assignment succeeds
    monkeypatch.setattr(
        ops_repo,
        "resolve_scope",
        lambda _a, _s: ops_repo.Scope(
            is_platform_admin=True,
            is_department_admin=False,
            department_ids=(),
            grievance_ids=(),
        ),
    )
    res1 = ob.propose_onboarding(_admin_actor(), _settings(), department_ids=["D001", "D002"])
    assert res1["created_count"] == 2
    res2 = ob.propose_onboarding(_admin_actor(), _settings(), department_ids=["D001", "D002"])
    assert res2["created_count"] == 0
    assert res2["deduped_existing_pending"] == 2

    p1_id = uuid.UUID(res1["created"][0]["proposal_id"])
    p2_id = uuid.UUID(res1["created"][1]["proposal_id"])

    # Stale policy snapshot rejected
    current_bundle = _make_v4_bundle(snapshot_id="snap-v4-NEW")

    class _DummyAiService:
        def __init__(self) -> None:
            self.published: list[uuid.UUID] = []

        def save_employee_draft(self, _actor: Any, dept_id: uuid.UUID, draft: Any) -> Any:
            return type("Saved", (), {"draft_version": 1})()

        def publish_employee(self, _actor: Any, dept_id: uuid.UUID, _req: Any) -> Any:
            self.published.append(dept_id)
            now = datetime.now(UTC)
            rev = DepartmentAgentRevisionRecord(
                id=uuid.uuid4(),
                department_agent_id=uuid.uuid4(),
                department_id=dept_id,
                revision_number=1,
                source_draft_version=1,
                config_snapshot={},
                content_sha256="a" * 64,
                publish_note="Test publish",
                published_by=_admin_actor().user_id,
                published_at=now,
            )
            emp = DepartmentAgentRecord.model_construct(
                id=rev.department_agent_id, department_id=dept_id
            )
            return PublishEmployeeResponse.model_construct(employee=emp, published_revision=rev)

    svc = _DummyAiService()
    with pytest.raises(HTTPException) as stale_exc:
        ob.decide_onboarding_proposal(
            _admin_actor(), _settings(), svc, p1_id, decision="approve", reason="Approve old"  # type: ignore[arg-type]
        )
    assert stale_exc.value.status_code == 409
    assert "STALE_POLICY_SNAPSHOT" in str(stale_exc.value.detail)

    # Restore matching snapshot, but simulate D002 already created -> batch partial failure!
    old_preview = ob.build_onboarding_preview_from_bundle(
        _make_v4_bundle(snapshot_id="snap-v4-old")
    )
    d002_entry = next(
        e for e in old_preview["departments"] if e["source_department_id"] == "D002"
    )
    d002_state = _state_from_preview_entry(d002_entry)
    current_bundle = _make_v4_bundle(
        snapshot_id="snap-v4-old",
        existing={uuid.UUID(d002_entry["department_id"]): d002_state},
    )
    batch = ob.approve_onboarding_proposals_batch(
        _admin_actor(),
        _settings(),
        svc,  # type: ignore[arg-type]
        proposal_ids=[p1_id, p2_id],
        reason="Batch approve test",
    )
    assert batch["succeeded"] == 1, batch
    assert batch["failed"] == 1, batch
    assert len(svc.published) == 1

    # Re-approving p1 is idempotently rejected (no duplicate revision)
    with pytest.raises(HTTPException) as dup_exc:
        ob.decide_onboarding_proposal(
            _admin_actor(), _settings(), svc, p1_id, decision="approve", reason="Retry"  # type: ignore[arg-type]
        )
    assert dup_exc.value.status_code == 409


def test_blocked_case_recovers_exactly_once(monkeypatch: pytest.MonkeyPatch) -> None:
    dept_id = uuid.uuid4()
    job_id = uuid.uuid4()
    grievance_id = uuid.uuid4()
    resumed_events: list[dict[str, Any]] = []
    retried: list[RetryJobRequest] = []

    class _FakeRes:
        def __init__(self, one: Any = None, many: list[Any] | None = None) -> None:
            self._one = one
            self._many = many or []

        def fetchone(self) -> Any:
            return self._one

        def fetchall(self) -> list[Any]:
            return self._many

    class _FakeConn:
        def execute(self, sql: str, params: tuple[Any, ...] = ()) -> _FakeRes:
            q = " ".join(sql.split())
            if "FROM app.department_agents" in q:
                return _FakeRes(one=(uuid.uuid4(), "active", uuid.uuid4()))
            if "FROM app.workflow_jobs j" in q:
                return _FakeRes(
                    many=[(job_id, grievance_id, "LS-2026-TEST01", "TRIAGE_PENDING", "DEAD_LETTER")]
                )
            if "FROM app.execution_events" in q:
                return _FakeRes(many=[(e["job_id"],) for e in resumed_events])
            return _FakeRes()

    @contextmanager
    def _fake_tx(_settings: Settings, actor_user_id: uuid.UUID | None = None):
        yield _FakeConn()

    class _FakeOps:
        def retry_job(self, _actor: Any, _jid: uuid.UUID, req: RetryJobRequest) -> None:
            retried.append(req)

    monkeypatch.setattr(ob, "open_backend_service_transaction", _fake_tx)
    monkeypatch.setattr(ops_repo, "lock_ledger", lambda _c: None)
    monkeypatch.setattr(
        ops_repo,
        "resolve_scope",
        lambda _a, _s: ops_repo.Scope(True, False, (), ()),
    )
    monkeypatch.setattr(
        ops_repo,
        "append_manager_event",
        lambda _c, _et, _cid, payload, **_kw: resumed_events.append(payload) or datetime.now(UTC),
    )

    first = ob.recover_cases_blocked_by_missing_employee(
        _admin_actor(), _settings(), _FakeOps(), dept_id  # type: ignore[arg-type]
    )
    assert first["recovered_count"] == 1
    assert retried[0].force is True

    second = ob.recover_cases_blocked_by_missing_employee(
        _admin_actor(), _settings(), _FakeOps(), dept_id  # type: ignore[arg-type]
    )
    assert second["recovered_count"] == 0
    assert second["skipped_already_recovered"] == 1
    assert len(retried) == 1


def test_diagnosis_dedup_provider_failure_and_channel_incidents(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    now = datetime.now(UTC)
    dept_id = uuid.uuid4()
    gid = uuid.uuid4()
    snapshot = Snapshot(
        grievances=[
            Row(
                id=gid,
                grievance_id=gid,
                tracking_ref="LS-1",
                department_id=dept_id,
                status="TRIAGE_PENDING",
                priority="HIGH",
                activity_at=now,
            )
        ],
        communications=[
            Row(
                id=uuid.uuid4(),
                grievance_id=gid,
                department_id=dept_id,
                channel="EMAIL",
                status="FAILED",
                error_code="535",
                source_table="app.department_email_outbound",
                activity_at=now - timedelta(minutes=5),
            ),
            Row(
                id=uuid.uuid4(),
                grievance_id=gid,
                department_id=dept_id,
                channel="WHATSAPP",
                status="FAILED",
                error_code="190",
                source_table="app.whatsapp_dispatches",
                activity_at=now - timedelta(minutes=5),
            ),
            Row(
                id=uuid.uuid4(),
                grievance_id=gid,
                department_id=dept_id,
                channel="PHONE_CALL",
                status="UNKNOWN",
                error_code="TIMEOUT",
                source_table="app.contractor_communication_logs",
                activity_at=now - timedelta(minutes=5),
            ),
        ],
    )
    findings = detect(snapshot, now)
    categories = {f.category for f in findings}
    assert "EMPLOYEE_UNAVAILABLE" in categories
    assert "CHANNEL_CREDENTIAL_FAILURE" in categories

    saved: list[dict[str, Any]] = []
    monkeypatch.setattr(
        ops_repo,
        "load_manager_events",
        lambda _c, _p, **_kw: list(saved),
    )
    monkeypatch.setattr(
        ops_repo,
        "append_manager_event",
        lambda _c, et, cid, payload, **_kw: saved.append(
            {"correlation_id": cid, "event_type": et, "safe_payload": payload}
        )
        or now,
    )

    class _BadModelTransport:
        def __init__(self) -> None:
            self.calls = 0

        def complete_turn(
            self,
            *,
            provider: str,
            model: str,
            temperature: float,
            messages: list[Any],
            tools: list[Any],
            timeout_seconds: float,
            max_tokens: int,
        ) -> ModelTurnResponse:
            assert max_tokens > 0
            assert provider and model
            self.calls += 1
            if self.calls == 1:
                return ModelTurnResponse(text="NOT VALID JSON {{{", tool_calls=[])
            raise ModelRuntimeError("timeout", "Provider timed out", status_code=503)

    tx = _BadModelTransport()
    first = ma.diagnose_findings(
        findings=findings,
        settings=_settings(),
        actor_kind="admin",
        actor_id="test",
        use_model=True,
        transport=tx,  # type: ignore[arg-type]
        max_model_calls=2,
        conn=object(),
    )
    assert first["diagnosed_new"] == len(findings)
    assert first["model_calls_made"] == 2
    assert all(item["auto_retry_external_action"] is False for item in first["items"])
    assert first["items"][0]["method"] == "deterministic_fallback"
    assert first["items"][0]["model_succeeded"] is False

    # Explicit AI diagnosis with strict-signature fake transport & valid citation upgrades once,
    # then skips repeated model calls for the same (incident_id, fingerprint)!
    class _GoodModelTransport:
        def __init__(self) -> None:
            self.calls = 0

        def complete_turn(
            self,
            *,
            provider: str,
            model: str,
            temperature: float,
            messages: list[Any],
            tools: list[Any],
            timeout_seconds: float,
            max_tokens: int,
        ) -> ModelTurnResponse:
            self.calls += 1
            user_data = json.loads(messages[1].content)
            cite = f"{user_data['source_table']}:{user_data['source_record_id']}"
            payload = {
                "summary": "Verified incident diagnosis grounded in source record.",
                "likely_root_cause": "Missing employee or channel credential failure.",
                "recommended_action": "ESCALATE_TO_ADMIN",
                "evidence_citations": [cite],
                "requires_human_approval": True,
                "uncertainty_note": "No auto-retry performed.",
            }
            return ModelTurnResponse(text=json.dumps(payload), tool_calls=[])

    good_tx = _GoodModelTransport()
    upgraded = ma.diagnose_findings(
        findings=findings,
        settings=_settings(),
        actor_kind="admin",
        actor_id="test",
        use_model=True,
        force_model_on_existing=True,
        transport=good_tx,  # type: ignore[arg-type]
        max_model_calls=len(findings),
        conn=object(),
    )
    assert upgraded["model_calls_made"] == len(findings)
    assert all(item["model_succeeded"] is True for item in upgraded["items"])
    assert all(item["method"].startswith("model:") for item in upgraded["items"])

    # Second run with unchanged findings skips 100% via model dedup and makes 0 LLM calls!
    good_tx.calls = 0
    second = ma.diagnose_findings(
        findings=findings,
        settings=_settings(),
        actor_kind="admin",
        actor_id="test",
        use_model=True,
        force_model_on_existing=True,
        transport=good_tx,  # type: ignore[arg-type]
        conn=object(),
    )
    assert second["diagnosed_new"] == 0
    assert second["skipped_dedup"] == len(findings)
    assert good_tx.calls == 0

    # Hallucinated citation must fail closed to deterministic_fallback!
    class _HallucinatingTransport:
        def complete_turn(
            self,
            *,
            provider: str,
            model: str,
            temperature: float,
            messages: list[Any],
            tools: list[Any],
            timeout_seconds: float,
            max_tokens: int,
        ) -> ModelTurnResponse:
            return ModelTurnResponse(
                text=json.dumps(
                    {
                        "summary": "Looks like a fake citation incident.",
                        "likely_root_cause": "Fabricated source.",
                        "recommended_action": "MANUAL_REVIEW",
                        "evidence_citations": ["app.fake_table:999"],
                        "requires_human_approval": True,
                    }
                ),
                tool_calls=[],
            )

    _diag, method, err_code, ok = ma._model_diagnosis(
        findings[0], _settings(), transport=_HallucinatingTransport()  # type: ignore[arg-type]
    )
    assert ok is False
    assert method == "deterministic_fallback"
    assert err_code == "ValueError"


def test_olostep_persistent_budget_cache_and_lab_protection(tmp_path: Path) -> None:
    db_file = tmp_path / "policy_monitor.sqlite3"
    repo1 = DurablePolicyMonitorRepository(db_file)
    repo2 = DurablePolicyMonitorRepository(db_file)  # simulates second worker/restart

    call_count = 0

    def _handler(request: httpx.Request) -> httpx.Response:
        nonlocal call_count
        call_count += 1
        return httpx.Response(
            200,
            json={
                "credits_consumed": 15,
                "result": {
                    "links": [
                        {
                            "url": "https://gr.maharashtra.gov.in/notice-2026.pdf",
                            "title": "Civic Notice 2026",
                        }
                    ]
                },
            },
        )

    transport = httpx.MockTransport(_handler)
    client1 = OlostepClient(
        api_key="test-key", daily_credit_limit=15, transport=transport, credit_store=repo1
    )
    client2 = OlostepClient(
        api_key="test-key", daily_credit_limit=15, transport=transport, credit_store=repo2
    )

    # First call spends 15/15 credits and caches search result
    found1 = asyncio.run(client1.search("civic notice 2026", host="gr.maharashtra.gov.in", limit=3))
    assert len(found1) == 1
    assert call_count == 1
    assert repo2.get_credits_used(datetime.now(UTC).date().isoformat()) == 15

    # Concurrent worker hitting DIFFERENT query is blocked by persistent daily budget!
    with pytest.raises(OlostepError) as budget_exc:
        asyncio.run(client2.search("different notice 2026", host="gr.maharashtra.gov.in", limit=3))
    assert budget_exc.value.code == "budget_reached"
    assert call_count == 1

    # Repeated identical query hits persistent cache (0 extra paid calls!)
    found_cached = asyncio.run(
        client2.search("civic notice 2026", host="gr.maharashtra.gov.in", limit=3)
    )
    assert len(found_cached) == 1
    assert call_count == 1

    # Concurrent atomic reservation check: only 1 of 2 threads gets a 15-credit slot
    db_file_2 = tmp_path / "race.sqlite3"
    r_race = DurablePolicyMonitorRepository(db_file_2)
    day = datetime.now(UTC).date().isoformat()
    results: list[bool] = []
    barrier = threading.Barrier(2)

    def _reserve() -> None:
        barrier.wait()
        results.append(r_race.reserve_credits(day, 15, 15))

    t1, t2 = threading.Thread(target=_reserve), threading.Thread(target=_reserve)
    t1.start()
    t2.start()
    t1.join()
    t2.join()
    assert sorted(results) == [False, True]

    # Comparison keeps lab policy protected and never auto-activates
    comp = ma.compare_notice_against_active_policy(
        notice_title="GR for C001 roads in Degloor",
        notice_text="Effective immediately, C001 road repairs in Degloor follow 2-day SLA rules.",
        effective_date=None,
        source_url="https://gr.maharashtra.gov.in/notice-2026.pdf",
        active_policy_version="V4",
        active_category_ids=["C001", "C002"],
        active_taluka_names=["Degloor", "Nanded"],
        lab_dataset_authoritative=True,
    )
    assert comp["auto_activated"] is False
    assert comp["lab_policy_protected"] is True
    assert "C001" in comp["matched_categories"]
    assert "Degloor" in comp["matched_talukas"]
    assert len(comp["uncertainty_notes"]) >= 2


def test_onboarding_and_config_proposal_event_families_isolated() -> None:
    from app.features.operations_intelligence import config_proposals as cp

    assert ob.PROPOSAL_CREATED.startswith("manager.onboarding_proposal.")
    assert cp.CREATED.startswith("manager.config_proposal.")
    assert ob.ONBOARDING_EVENT_FAMILY != "config_proposal"
    assert ob.PROPOSAL_CREATED != cp.CREATED


def test_policy_research_end_to_end_fake_olostep_and_typed_review(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    from app.features.ai_support.config import AiSupportSettings
    from app.features.public_info import dependencies as pi_deps
    from app.features.public_info.policy_monitor import (
        FetchedSourcePayload,
        PolicyMonitorService,
    )
    from app.features.public_info.schemas import PolicySourceRecord

    db_file = tmp_path / "mgr_policy.sqlite3"
    monitor_repo = DurablePolicyMonitorRepository(db_file)
    root_src = PolicySourceRecord(
        source_id="mh-gr-test",
        name="Maharashtra Civic GR Portal",
        jurisdiction="Maharashtra",
        source_kind="state_gr",
        url="https://gr.maharashtra.gov.in/",
        department_code="D001",
    )
    monitor_repo.upsert_source(root_src)

    def _olostep_handler(request: httpx.Request) -> httpx.Response:
        if str(request.url).endswith("/searches"):
            return httpx.Response(
                200,
                json={
                    "credits_consumed": 15,
                    "result": {
                        "links": [
                            {
                                "url": "https://gr.maharashtra.gov.in/gr-c001-degloor-2026.html",
                                "title": "Road Repair GR C001 Degloor",
                            }
                        ]
                    },
                },
            )
        return httpx.Response(
            200,
            json={
                "credits_consumed": 1,
                "result": {
                    "page_metadata": {"status_code": 200},
                    "markdown_content": (
                        "Government Resolution effective 2026-12-01. "
                        "For category C001 road pothole grievances in Degloor taluka, "
                        "departments must inspect and repair within 2 days with photo evidence. "
                        "Issued by Public Works Department Maharashtra."
                    ),
                },
            },
        )

    fake_olostep = OlostepClient(
        api_key="test-key",
        daily_credit_limit=30,
        transport=httpx.MockTransport(_olostep_handler),
        credit_store=monitor_repo,
    )

    class _FakeDirectFetcher:
        async def fetch(self, source: Any, *, timeout_seconds: float) -> FetchedSourcePayload:
            return FetchedSourcePayload(
                status_code=200,
                text_body=(
                    "Government Resolution effective 2026-12-01. "
                    "For category C001 road pothole grievances in Degloor taluka, "
                    "departments must inspect and repair within 2 days with photo evidence. "
                    "Issued by Public Works Department Maharashtra."
                ),
                content_type="text/plain",
            )

    ai_cfg = AiSupportSettings(
        _env_file=None,
        policy_monitoring_enabled=True,
        policy_lab_dataset_authoritative=True,
    )
    bundle = _make_v4_bundle()
    recorded_events: list[dict[str, Any]] = []

    @contextmanager
    def _fake_tx(_settings: Settings, actor_user_id: uuid.UUID | None = None):
        yield object()

    monkeypatch.setattr(ma, "open_backend_service_transaction", _fake_tx)
    monkeypatch.setattr(onboarding := ob, "load_db_onboarding_bundle", lambda _c, _s: bundle)
    assert onboarding is ob
    monkeypatch.setattr(
        ops_repo, "resolve_scope", lambda _a, _s: ops_repo.Scope(True, False, (), ())
    )
    monkeypatch.setattr(
        ops_repo,
        "append_manager_event",
        lambda _c, et, cid, pl, **_kw: recorded_events.append(pl) or datetime.now(UTC),
    )
    monkeypatch.setattr("app.features.ai_support.config.get_ai_support_settings", lambda: ai_cfg)
    monkeypatch.setattr(pi_deps, "get_olostep_client", lambda _cfg: fake_olostep)
    monkeypatch.setattr(pi_deps, "get_policy_monitor_repository", lambda: monitor_repo)
    monkeypatch.setattr(
        pi_deps,
        "get_policy_monitor_service",
        lambda repo, ai_settings, olostep: PolicyMonitorService(
            repo=repo, settings=ai_settings, fetcher=_FakeDirectFetcher()
        ),
    )

    out = ma.run_manager_task(
        _admin_actor(),
        _settings(),
        ma.ManagerTaskRequest(
            task_type="policy_research",
            policy_source_id="mh-gr-test",
            search_limit=2,
        ),
    )
    assert out["outcome"] == "SUCCEEDED"
    assert out["result"]["auto_activated"] is False
    assert len(out["result"]["comparisons"]) == 1
    comp = out["result"]["comparisons"][0]
    assert comp["lab_policy_protected"] is True
    assert comp["content_hash"]
    assert comp["source_url"] == "https://gr.maharashtra.gov.in/gr-c001-degloor-2026.html"
    assert "C001" in comp["matched_categories"]
    assert "Degloor" in comp["matched_talukas"]


def test_all_240_v4_local_rules_effective_policy_resolver() -> None:
    from app.features.department_ai.classification_schemas import (
        CatalogueCategoryEntry,
        CatalogueDepartmentEntry,
        CatalogueJurisdictionEntry,
        CatalogueLocalRuleEntry,
        ClassificationCatalogue,
    )

    snap = load_policy_snapshot("V4")
    assert len(snap.local_rules) == 240

    dept_ids = {
        code: uuid.uuid5(uuid.NAMESPACE_DNS, f"dept.{code}") for code in sorted(snap.departments)
    }
    depts = [
        CatalogueDepartmentEntry(
            department_id=dept_ids[code],
            source_department_id=code,
            department_name=str(d["department_name"]),
        )
        for code, d in sorted(snap.departments.items())
    ]
    taluka_ids = {
        r.taluka: uuid.uuid5(uuid.NAMESPACE_DNS, f"taluka.{r.taluka}")
        for r in snap.local_rules.values()
    }
    jurs = [
        CatalogueJurisdictionEntry(
            id=tid,
            jurisdiction_code=f"MH-ND-{name[:4].upper()}",
            name=name,
            jurisdiction_level="TALUKA",
        )
        for name, tid in sorted(taluka_ids.items())
    ]
    cats = [
        CatalogueCategoryEntry(
            category_id=c.category_id,
            category_name=c.category,
            subcategory=c.subcategory,
            responsible_department_id=dept_ids[c.responsible_department_id],
            source_department_id=c.responsible_department_id,
            department_name=str(snap.departments[c.responsible_department_id]["department_name"]),
            sla_days=int(c.sla_days),
            sensitive=bool(c.sensitive),
            identity_hiding=bool(c.identity_hiding),
            auto_resolution_allowed=bool(c.auto_resolution_allowed),
            default_priority=str(c.default_priority),
            policy_version=snap.version_tag,
        )
        for c in snap.categories.values()
    ]
    lrs = [
        CatalogueLocalRuleEntry(
            category_id=r.category_id,
            taluka_name=r.taluka,
            jurisdiction_id=taluka_ids[r.taluka],
            department_id=dept_ids[r.department_id],
            source_department_id=r.department_id,
            department_name=str(snap.departments[r.department_id]["department_name"]),
            sla_days=int(r.sla_days),
            require_review=bool(r.require_review),
            policy_version=snap.version_tag,
        )
        for r in snap.local_rules.values()
    ]
    catalogue = ClassificationCatalogue(
        catalogue_version=snap.version_tag,
        departments=depts,
        jurisdictions=jurs,
        categories=cats,
        local_rules=lrs,
        policy_version=snap.version_tag,
    )

    for r in snap.local_rules.values():
        # Must match BOTH by jurisdiction_id AND by taluka_name fallback!
        eff_id = catalogue.resolve_effective_policy(r.category_id, taluka_ids[r.taluka])
        eff_name = catalogue.resolve_effective_policy(r.category_id, None, taluka_name=r.taluka)
        assert eff_id is not None and eff_name is not None
        assert eff_id["source_department_id"] == r.department_id
        assert eff_name["source_department_id"] == r.department_id
        assert eff_id["sla_days"] == int(r.sla_days)
        assert eff_id["local_rule_applied"] is True
        cat = snap.categories[r.category_id]
        if r.require_review or cat.sensitive or cat.identity_hiding:
            assert eff_id["requires_human_review"] is True
            assert eff_id["auto_resolution_allowed"] is False
