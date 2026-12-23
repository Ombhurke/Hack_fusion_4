"""Targeted regression tests for Admin QA Follow-Up backend fixes (AQA-12, F9-04, F10-04)."""

from __future__ import annotations

import uuid
from contextlib import contextmanager
from datetime import UTC, datetime, timedelta
from unittest.mock import MagicMock

from app.core.config import Settings
from app.features.access_hierarchy.service import evaluate_access
from app.features.department_ai.operations_lifecycle_repository import _compute_provider_health
from app.features.department_ai.operations_split_repository import _OperationsSplitMixin


def _settings(**overrides: object) -> Settings:
    base = {
        "app_env": "test",
        "supabase_url": "https://example.supabase.co",
        "supabase_project_ref": "example",
        "supabase_publishable_key": "sb_publishable_test",
        "database_url": "postgresql://hackfusion_app:pw@localhost:5432/postgres",
    }
    base.update(overrides)
    return Settings(**base)


def test_aqa12_platform_admin_remains_denied_case_access_with_dual_scope_reason(
    monkeypatch,
) -> None:
    admin_id = uuid.uuid4()

    @contextmanager
    def _tx(_uid, settings=None):
        conn = MagicMock()

        def _exec(sql: str, params=None):
            cur = MagicMock()
            if "FROM app.platform_admins" in sql:
                cur.fetchone.return_value = (True,)
            else:
                cur.fetchall.return_value = []
            return cur

        conn.cursor.return_value.__enter__.return_value.execute = lambda sql, params=None: None
        conn.cursor.return_value.__enter__.return_value.fetchall.return_value = []
        conn.execute.side_effect = _exec
        yield conn

    monkeypatch.setattr("app.features.access_hierarchy.service.open_rls_transaction", _tx)
    monkeypatch.setattr(
        "app.features.access_hierarchy.service.is_active_platform_admin", lambda _c, _u: True
    )
    monkeypatch.setattr(
        "app.features.access_hierarchy.service.resolve_actor_tier", lambda _c, _u: "citizen"
    )

    resp = evaluate_access(admin_id, "grievance:view_dept", _settings())
    assert resp.is_allowed is False
    assert resp.effective_role == "citizen"
    assert resp.is_platform_admin is True
    assert "Platform administrator scope is active" in resp.reason
    assert "active departmental staff assignment" in resp.reason


def test_aqa12_expired_officer_assignment_falls_back_to_citizen_denied(monkeypatch) -> None:
    user_id = uuid.uuid4()
    past = datetime.now(UTC) - timedelta(days=1)

    @contextmanager
    def _tx(_uid, settings=None):
        conn = MagicMock()
        cur = conn.cursor.return_value.__enter__.return_value
        cur.fetchall.return_value = [("officer", past)]
        yield conn

    monkeypatch.setattr("app.features.access_hierarchy.service.open_rls_transaction", _tx)
    monkeypatch.setattr(
        "app.features.access_hierarchy.service.is_active_platform_admin", lambda _c, _u: False
    )

    resp = evaluate_access(user_id, "grievance:view_dept", _settings())
    assert resp.is_allowed is False
    assert resp.effective_role == "citizen"
    assert resp.is_platform_admin is False


def test_f9_04_provider_health_matches_runtime_key_resolution() -> None:
    # Only OpenAI key set with Gemini default -> Gemini & Gemini embedding stay unconfigured.
    s = _settings(
        llm_provider="gemini",
        gemini_api_key="",
        llm_api_key="",
        openai_api_key="sk-test-openai-only",
        anthropic_api_key="",
        embedding_provider="gemini",
        embedding_api_key="",
        embedding_model="gemini-embedding-001",
    )
    by_id = {p.provider_id: p for p in _compute_provider_health(s)}
    assert set(by_id.keys()) == {
        "google_gemini",
        "openai_compatible",
        "anthropic",
        "local_vllm",
        "embedding_provider",
    }
    assert by_id["google_gemini"].configured is False
    assert by_id["openai_compatible"].configured is True
    assert by_id["anthropic"].configured is False
    assert by_id["local_vllm"].configured is False
    assert by_id["embedding_provider"].configured is False

    # Anthropic + generic llm_api_key matching provider
    s2 = _settings(
        llm_provider="anthropic",
        llm_api_key="ant-key",
        gemini_api_key="",
        openai_api_key="",
    )
    by_id2 = {p.provider_id: p for p in _compute_provider_health(s2)}
    assert by_id2["anthropic"].configured is True
    assert by_id2["google_gemini"].configured is False

    # Local vLLM configured only when llm_provider == local_vllm AND local_vllm_base_url set
    s3 = _settings(llm_provider="local_vllm", local_vllm_base_url="http://localhost:8080/v1")
    by_id3 = {p.provider_id: p for p in _compute_provider_health(s3)}
    assert by_id3["local_vllm"].configured is True


def test_f10_04_split_inventory_exposes_normalized_open_items_and_counts() -> None:
    mixin = _OperationsSplitMixin()
    src_id = uuid.uuid4()
    wi_run = uuid.uuid4()
    wi_q = uuid.uuid4()
    g1 = uuid.uuid4()
    g2 = uuid.uuid4()
    j1 = uuid.uuid4()
    rev1 = uuid.uuid4()

    class _FakeConn:
        def execute(self, sql: str, params=None):
            res = MagicMock()
            if "FROM app.departments" in sql:
                res.fetchone.return_value = None
                res.fetchall.return_value = []
            elif "FROM app.department_ai_work_items" in sql:
                res.fetchall.return_value = [
                    (wi_run, "RUNNING", rev1, g1, j1),
                    (wi_q, "QUEUED_FOR_EMPLOYEE", None, g2, j1),
                ]
            elif "FROM app.ai_action_approvals" in sql:
                res.fetchone.return_value = (1,)
            elif "FROM app.grievances" in sql:
                res.fetchone.return_value = (4,)
            else:
                res.fetchall.return_value = []
                res.fetchone.return_value = None
            return res

    inv, conflicts = mixin._evaluate_split_conflicts(
        conn=_FakeConn(),
        source_dept_id=src_id,
        successors=[],
        routing_rules=[],
        work_decisions=[],
    )
    assert inv["open_count"] == 2
    assert inv["queued_count"] == 1
    assert inv["running_count"] == 1
    assert inv["waiting_approval_count"] == 1
    assert inv["historical_grievances_preserved"] == 4
    assert len(inv["items"]) == 2
    run_item = next(i for i in inv["items"] if i["work_item_id"] == str(wi_run))
    assert run_item["is_running"] is True
    assert run_item["grievance_id"] == str(g1)
    assert any(c.code == "PENDING_APPROVALS_PRESENT" for c in conflicts)
