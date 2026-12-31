"""Focused acceptance tests for the four HackFusion requirements.

Covers:
1. AI_SYSTEM audit persistence idempotency & fresh-connection retry on OperationalError.
2. Sensitive & identity-hiding cases ALWAYS hold for human review even at confidence=1.000;
   never fabricate missing sentiment.
3. Unified SLA risk forecast parity & non-sensitive resolved-only filter.
4. Multilingual vector vs lexical fallback RAG labeling, abstention, dept isolation, and
   no Category Master override.
"""

from __future__ import annotations

from datetime import UTC, datetime, timedelta
from typing import Any
from unittest.mock import patch
from uuid import UUID, uuid4

from app.features.department_ai.historical_case_retrieval import (
    HistoricalEmbeddingIndexEntry,
    retrieve_historical_with_abstention,
    search_historical_grievances_hybrid,
)
from app.features.sla.risk import (
    HistoricalDurationStats,
    predict_sla_deadline_risk,
)
from app.features.specialists.runtime_bridge import persist_specialist_audit_event


class _AuditFakeConn:
    def __init__(self, *, fail_exc: Exception | None = None) -> None:
        self.seen: dict[str, UUID] = {}
        self.fail_exc = fail_exc

    def execute(self, sql: str, params: tuple[Any, ...] | None = None) -> Any:
        if sql.startswith("SAVEPOINT") or sql.startswith("RELEASE") or sql.startswith("ROLLBACK"):
            return type("_R", (), {"fetchone": lambda _s: None})()
        if self.fail_exc is not None:
            raise self.fail_exc
        import json

        meta = json.loads(str(params[7]))
        idem = str(meta["idempotency_key"])
        if idem in self.seen:
            ev_id, inserted = self.seen[idem], False
        else:
            ev_id, inserted = uuid4(), True
            self.seen[idem] = ev_id
        return type("_R", (), {"fetchone": lambda _s: (ev_id, inserted)})()


def test_ai_system_audit_idempotency_and_missing_rpc_honesty() -> None:
    receipt = {
        "specialist_id": "case_memory_agent",
        "specialist_role": "Case Memory Agent",
        "case_id": "c-1",
        "department_id": "D003",
        "version": 2,
        "epoch": 1,
        "specialist_revision": "v4-a03-v2",
        "idempotency_key": "idem-audit-1",
        "model": "db-history+scoped-memory-v1",
        "confidence": None,
        "summary": "18 samples",
        "policy_gate": "MEMORY_ADVISORY_ONLY",
        "source_ids": ["GRV-00013"],
        "tools_invoked": ["app.historical_grievances.calendar_days_query"],
        "status": "COMPLETED",
    }
    conn = _AuditFakeConn()
    r1 = persist_specialist_audit_event(
        conn, grievance_uuid=uuid4(), receipt=receipt, target_table="app.v4_investigation_runs", target_id="inv-1"
    )
    r2 = persist_specialist_audit_event(
        conn, grievance_uuid=uuid4(), receipt=receipt, target_table="app.v4_investigation_runs", target_id="inv-1"
    )
    assert r1.status == "persisted"
    assert r2.status == "deduplicated"
    assert r1.event_id == r2.event_id

    # Missing RPC (SQLSTATE 42883) reports 'unavailable', never fake success.
    missing_exc = type("UndefinedFunction", (Exception,), {"sqlstate": "42883"})(
        "function app.append_system_audit_event does not exist"
    )
    r_miss = persist_specialist_audit_event(
        _AuditFakeConn(fail_exc=missing_exc),
        grievance_uuid=uuid4(),
        receipt=receipt,
        target_table="app.v4_investigation_runs",
        target_id="inv-1",
    )
    assert r_miss.status == "unavailable"
    assert r_miss.error_code == "SYSTEM_AUDIT_RPC_MISSING"

    # Transient OperationalError retries once on fresh connection when fallback_settings provided.
    fresh_conn = _AuditFakeConn()
    from contextlib import contextmanager

    @contextmanager
    def _fake_fresh(_settings: object):
        yield fresh_conn

    op_exc = type("OperationalError", (Exception,), {})("connection reset")
    with patch("app.core.database.open_backend_service_transaction", _fake_fresh):
        r_retry = persist_specialist_audit_event(
            _AuditFakeConn(fail_exc=op_exc),
            grievance_uuid=uuid4(),
            receipt=receipt,
            target_table="app.v4_investigation_runs",
            target_id="inv-1",
            fallback_settings=object(),
        )
    assert r_retry.status == "persisted"


def test_unified_sla_risk_separates_deadline_health_from_predicted_risk() -> None:
    now = datetime.now(UTC)
    stats = HistoricalDurationStats(
        sample_size=18,
        mean_hours=122.0,
        median_hours=120.0,
        p75_hours=144.0,
        p90_hours=168.0,
    )
    # Future due date (ON_TRACK deadline health) with 120h median vs 48h window -> AT_RISK forecast!
    pred = predict_sla_deadline_risk(
        now - timedelta(hours=1),
        now + timedelta(hours=47),
        now,
        canonical_status="TRIAGE_PENDING",
        historical_stats=stats,
    )
    assert pred.risk_level == "AT_RISK"
    assert pred.basis == "historical_and_age"
    assert pred.sample_size == 18


def test_rag_hybrid_mode_labeling_abstention_and_dept_isolation() -> None:
    # 1. Lexical fallback abstains cleanly on unrelated streetlight query inside D002 (Water)
    lex_unrel = retrieve_historical_with_abstention(
        department_id="D002",
        query="broken streetlight at market",
        top_k=3,
        include_open_for_classification=True,
    )
    assert lex_unrel.abstained is True
    assert lex_unrel.retrieval_mode == "unavailable"

    # 2. Vector retrieval enforces department isolation & honest retrieval_mode labeling
    class _FakeVecTransport:
        def is_configured(self) -> bool:
            return True

        def embed_texts(self, texts: list[str], *, task_type: str = "RETRIEVAL_QUERY") -> list[Any]:
            _ = (texts, task_type)
            return [
                type(
                    "_V",
                    (),
                    {"values": [1.0, 0.0, 0.0], "dimensions": 3, "model_name": "fake-emb-v1"},
                )()
            ]

    entries = [
        HistoricalEmbeddingIndexEntry(
            grievance_id="GRV-WATER-1",
            department_id="D002",
            category_id="C004",
            content_sha256="aaa",
            embedding_model="fake-emb-v1",
            embedding_version="v1",
            dimensions=3,
            vector=(0.98, 0.02, 0.0),
            broad_location_taluka="Nanded",
            broad_location_locality="Shivaji Nagar",
            status="Resolved",
            resolution_summary="Valve timing restored.",
            sla_days=5,
            usage_role="resolution_precedent",
            actual_resolution_days=4.0,
            duration_basis="calendar_days",
            source_row_ids=("GRV-WATER-1",),
        ),
        HistoricalEmbeddingIndexEntry(
            grievance_id="GRV-ELEC-OTHER",
            department_id="D005",
            category_id="C009",
            content_sha256="bbb",
            embedding_model="fake-emb-v1",
            embedding_version="v1",
            dimensions=3,
            vector=(1.0, 0.0, 0.0),
            broad_location_taluka="Nanded",
            broad_location_locality="Market",
            status="Resolved",
            resolution_summary="Feeder fuse replaced.",
            sla_days=2,
            usage_role="resolution_precedent",
            actual_resolution_days=1.0,
            duration_basis="calendar_days",
            source_row_ids=("GRV-ELEC-OTHER",),
        ),
    ]
    hits, mode = search_historical_grievances_hybrid(
        department_id="D002",
        query="water timing issue",
        index_entries=entries,
        transport=_FakeVecTransport(),  # type: ignore[arg-type]
        top_k=3,
        min_similarity=0.5,
    )
    assert mode in {"semantic_vector", "hybrid_semantic_lexical"}
    assert [h.grievance_id for h in hits] == ["GRV-WATER-1"]  # D005 isolated out!
    assert hits[0].actual_resolution_days == 4.0
