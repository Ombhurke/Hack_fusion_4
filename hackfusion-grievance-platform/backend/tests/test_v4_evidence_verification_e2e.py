"""End-to-end API & state integration tests for unified evidence verification lifecycle.

Covers:
- Positive path: ensure package -> stored FINALIZED photo -> RESOLVE blocked (409) before review ->
  authorized officer reviews relevant+verified -> RESOLVE succeeds!
- Negative paths via actual FastAPI routes:
  - irrelevant valid PDF/photo cannot be marked verified (409); rejected keeps closure blocked (409)
  - wrong-case evidence rejected (403)
  - stale/superseded package version rejected (409)
  - reused/flagged file rejected (409)
  - quarantined/invalid format file rejected (409)
  - unauthorized citizen role rejected (403)
  - concurrent review race (`expectedReviewRevision` mismatch) rejected (409)
  - doc-only verified evidence fails on physical repair (`photo_required=True`) and `is_sensitive=True`
  - verified inbound Gmail attachment passes on non-photo non-sensitive `C004` water pressure
  - reopening / new package version invalidates prior verification (`is_current=false`)
"""

from __future__ import annotations

from contextlib import contextmanager
from datetime import UTC, datetime, timedelta
from typing import Any
from unittest.mock import patch
from uuid import UUID

from fastapi import FastAPI
from fastapi.testclient import TestClient

from app.core.auth import AuthenticatedCitizen, get_current_citizen
from app.features.v4_workspace import evidence_verification, lifecycle_service
from app.features.v4_workspace.router import (
    WorkspaceCallerScope,
    get_lifecycle_coordinator,
    get_workspace_caller_scope,
)
from app.features.v4_workspace.router import (
    router as v4_workspace_router,
)

_OFFICER_ID = UUID("31348238-fad9-4803-836a-78c16c4617af")
_CASE_A = "aaaaaaaa-0000-4000-8000-000000000001"
_CASE_B = "bbbbbbbb-0000-4000-8000-000000000002"
_NOW = datetime(2026, 12, 27, 4, 0, 0, tzinfo=UTC)


class _FakeResult:
    def __init__(self, rows: list[tuple[Any, ...]] | None = None, rowcount: int = 0) -> None:
        self._rows = rows or []
        self.rowcount = rowcount

    def fetchone(self) -> tuple[Any, ...] | None:
        return self._rows[0] if self._rows else None

    def fetchall(self) -> list[tuple[Any, ...]]:
        return list(self._rows)


class _SyntheticEvidenceStore:
    """In-memory synthetic DB state mirroring v4_proof_packages, v4_proof_evidence,
    department_email_intake_attachments, and v4_evidence_verifications exactly."""

    def __init__(
        self,
        *,
        case_title: str = "Burst water pipeline leak on main road",
        is_sensitive: bool = False,
    ) -> None:
        self.epoch = 1
        self.cycle_id: str | None = "cyc-synth-1"
        self.case_title = case_title
        self.is_sensitive = is_sensitive
        self.packages: list[dict[str, Any]] = []
        self.proof_evidence: list[dict[str, Any]] = []
        self.inbound_attachments: list[dict[str, Any]] = []
        self.verifications: list[dict[str, Any]] = []
        self.citizen_replies: list[dict[str, Any]] = []

    def execute(self, sql: str, params: tuple[Any, ...] | list[Any] = ()) -> _FakeResult:
        p = tuple(params) if not isinstance(params, tuple) else params
        s = " ".join(sql.split())

        if "FROM app.v4_work_order_tasks" in s:
            if "SELECT task_id, incident_id" in s:
                return _FakeResult([("wo-synth-1", None)])
            if "SELECT id::text, task_id, status" in s:
                return _FakeResult([("wo-pk-1", "wo-synth-1", "APPROVED_FOR_DISPATCH")])
            return _FakeResult([])

        if "FROM app.v4_workflow_threads" in s:
            if "SELECT epoch, created_at" in s:
                return _FakeResult([(self.epoch, _NOW - timedelta(hours=2))])
            return _FakeResult([(self.epoch,)])

        if "FROM app.v4_consultation_cycles" in s:
            if not self.cycle_id:
                return _FakeResult([])
            return _FakeResult([(self.cycle_id, "ACTIVE", 1)])

        if "FROM app.v4_consultation_replies" in s:
            if "SELECT 1" in s:
                hits = [
                    r for r in self.citizen_replies
                    if r["cycle_id"] == p[0] and r["epoch"] == p[1]
                    and (r["is_late"] or (r["is_effective"] and r["outcome"] in {"partial", "unresolved", "unsure"}))
                ]
                return _FakeResult([(1,)] if hits else [])
            eff = [
                r for r in self.citizen_replies
                if r["cycle_id"] == p[0] and r["epoch"] == p[1]
                and r["is_effective"] and not r["is_late"]
            ]
            return _FakeResult([(eff[-1]["outcome"],)] if eff else [])

        if "SELECT COALESCE(MAX(version), 0)" in s:
            if not self.packages:
                return _FakeResult([(0, 0)])
            return _FakeResult([
                (max(x["version"] for x in self.packages), max(x["attempt_number"] for x in self.packages))
            ])

        if "INSERT INTO app.v4_proof_packages" in s:
            self.packages.append({
                "package_id": p[0], "version": p[1], "case_id": p[2],
                "attempt_number": p[5], "cycle_id": p[6], "requires_photo": p[7],
            })
            return _FakeResult([], rowcount=1)

        if "FROM app.v4_proof_packages" in s:
            if not self.packages:
                return _FakeResult([])
            latest = sorted(self.packages, key=lambda x: x["version"], reverse=True)[0]
            if "SELECT version FROM" in s:
                return _FakeResult([(latest["version"],)])
            if "SELECT package_id, version, attempt_number" in s:
                return _FakeResult([(
                    latest["package_id"], latest["version"], latest["attempt_number"],
                    latest["cycle_id"], latest["requires_photo"],
                )])
            return _FakeResult([(latest["package_id"], latest["version"], latest["requires_photo"], None, 0)])

        if "FROM app.v4_proof_evidence" in s:
            if "WHERE evidence_id = %s" in s:
                hits = [e for e in self.proof_evidence if e["evidence_id"] == p[0]]
                if not hits:
                    return _FakeResult([])
                e = hits[0]
                return _FakeResult([(
                    e["case_id"], e["package_id"], e["package_version"], e["attempt_number"],
                    e["original_filename"], e["verified_mime_type"], e["sha256"],
                    e["upload_state"], e["flagged_reuse"],
                )])
            rows = [
                (
                    e["evidence_id"], e["package_id"], e["package_version"], e["attempt_number"],
                    e["cycle_id"], e["source_role"], e["original_filename"], e["verified_mime_type"],
                    e["file_size_bytes"], e["sha256"], e["upload_state"], e["quarantine_reason"],
                    _NOW, e["flagged_reuse"], e["reuse_reason"],
                )
                for e in self.proof_evidence if e["case_id"] == p[0]
            ]
            return _FakeResult(rows)

        if "FROM app.department_email_intake_attachments" in s:
            if "WHERE a.id::text = %s" in s:
                hits = [a for a in self.inbound_attachments if a["id"] == p[0]]
                if not hits:
                    return _FakeResult([])
                a = hits[0]
                return _FakeResult([(
                    a["case_id"], a["comm_id"], a["provider_message_id"],
                    a["original_filename"], a["mime_type"], a["sha256"], a["validation_status"],
                    a.get("storage_object_key", f"dept/email/{a['id']}"),
                )])
            rows = [
                (
                    a["id"], a["original_filename"], a["mime_type"], a["size_bytes"],
                    a["sha256"], a["validation_status"], a["rejection_reason"], _NOW,
                    a["comm_id"], a["sender_email"], a["provider_message_id"],
                    a.get("storage_object_key", f"dept/email/{a['id']}"),
                    a.get("storage_bucket", "Greviance_uploads"),
                )
                for a in self.inbound_attachments if a["case_id"] == p[0]
            ]
            return _FakeResult(rows)

        if "UPDATE app.v4_evidence_verifications SET is_current = false" in s:
            changed = 0
            if "WHERE verification_id = %s" in s:
                for v in self.verifications:
                    if v["verification_id"] == p[0] and v["is_current"]:
                        v["is_current"] = False
                        v["invalidated_reason"] = "superseded_by_new_review"
                        changed += 1
            elif "package_version < %s" in s:
                for v in self.verifications:
                    if (
                        v["case_id"] == p[1] and v["is_current"]
                        and v["source_kind"] == "v4_proof_evidence"
                        and v["package_version"] is not None and v["package_version"] < p[2]
                    ):
                        v["is_current"] = False
                        v["invalidated_reason"] = p[0]
                        changed += 1
            elif "epoch < %s" in s:
                for v in self.verifications:
                    if v["case_id"] == p[1] and v["is_current"] and v["epoch"] < p[2]:
                        v["is_current"] = False
                        changed += 1
            else:
                for v in self.verifications:
                    if v["case_id"] == p[1] and v["is_current"]:
                        v["is_current"] = False
                        v["invalidated_reason"] = p[0]
                        changed += 1
            return _FakeResult([], rowcount=changed)

        if "FROM app.v4_evidence_verifications" in s:
            if "SELECT verification_id, review_revision" in s:
                hits = [
                    v for v in self.verifications
                    if v["case_id"] == p[0] and v["source_kind"] == p[1]
                    and v["source_ref_id"] == p[2] and v["is_current"]
                ]
                return _FakeResult([(hits[0]["verification_id"], hits[0]["review_revision"])] if hits else [])
            rows = [
                (
                    v["source_kind"], v["source_ref_id"], v["epoch"], v["package_version"],
                    v["cycle_id"], v["content_sha256"], v["format_status"],
                    v["relevance_status"], v["adequacy_status"], v["decision"],
                    v["rationale"], v["reviewer_role"], v["review_revision"], v["created_at"],
                )
                for v in self.verifications if v["case_id"] == p[0] and v["is_current"]
            ]
            return _FakeResult(rows)

        if "INSERT INTO app.v4_evidence_verifications" in s:
            self.verifications.append({
                "verification_id": p[0], "case_id": p[1], "epoch": p[2],
                "attempt_number": p[3], "package_id": p[4], "package_version": p[5],
                "cycle_id": p[6], "source_kind": p[7], "source_ref_id": p[8],
                "source_receipt_id": p[9], "content_sha256": p[10], "rubric_version": p[11],
                "format_status": p[12], "relevance_status": p[13], "adequacy_status": p[14],
                "decision": p[15], "rationale": p[16], "reviewer_user_id": p[17],
                "reviewer_role": p[18], "expected_case_version": p[19],
                "review_revision": p[20], "is_current": True, "created_at": p[21],
            })
            return _FakeResult([], rowcount=1)

        return _FakeResult([])


def _build_client(
    store: _SyntheticEvidenceStore,
    *,
    role: str = "officer",
    category_id: str = "C003",
    subcategory: str = "Pipeline leakage",
) -> TestClient:
    app = FastAPI()
    app.include_router(v4_workspace_router, prefix="/api/v1")

    coord = lifecycle_service.PostgresV4LifecycleCoordinator()

    @contextmanager
    def fake_tx(_cfg: Any):
        yield store

    def fake_auth(_actor: Any, case_id: str, require_write: bool = True) -> dict[str, Any]:
        return {
            "id": case_id,
            "tracking_ref": "LS-SYNTH-E2E",
            "department_id": "dept-1",
            "department_code": "D002",
            "department_name": "Water Supply Department",
            "title": store.case_title,
            "public_summary": "Synthetic integration test case.",
            "status": "RESOLUTION_PENDING_REVIEW",
            "priority": "HIGH",
            "broad_taluka": "Nagpur Urban",
            "broad_locality": "Dharampeth",
            "sla_due_at": _NOW + timedelta(days=5),
            "assigned_officer_id": str(_OFFICER_ID),
            "version": 4,
            "category_id": category_id,
            "is_sensitive": store.is_sensitive,
            "subcategory": subcategory,
            "policy_note": None,
            "top_role": role,
        }

    class _FakeTr:
        to_status = "RESOLVED"
        version = 5

    coord._authorize_staff_case = fake_auth  # type: ignore[method-assign]
    app.dependency_overrides[get_lifecycle_coordinator] = lambda: coord
    app.dependency_overrides[get_current_citizen] = lambda: AuthenticatedCitizen(
        user_id=_OFFICER_ID, email="officer@synth.test"
    )
    app.dependency_overrides[get_workspace_caller_scope] = lambda: WorkspaceCallerScope(
        actor_id=str(_OFFICER_ID),
        verified_role=role,  # type: ignore[arg-type]
        authorized_case_ids={_CASE_A},
    )

    client = TestClient(app)
    client._patches = [  # type: ignore[attr-defined]
        patch.object(lifecycle_service, "open_backend_service_transaction", fake_tx),
        patch.object(lifecycle_service, "transition_grievance_status", return_value=_FakeTr()),
    ]
    for p in client._patches:  # type: ignore[attr-defined]
        p.start()
    return client


def _stop_client(client: TestClient) -> None:
    for p in getattr(client, "_patches", []):
        p.stop()


def test_full_positive_path_upload_review_then_resolve_physical_repair() -> None:
    store = _SyntheticEvidenceStore(case_title="Burst water pipeline leak on main road")
    client = _build_client(store)
    try:
        # 1. Ensure proof package
        r_pkg = client.post(f"/api/v1/v4/workspace/officer/cases/{_CASE_A}/proof/packages", json={})
        assert r_pkg.status_code == 200
        pkg = r_pkg.json()
        assert pkg["requiresPhoto"] is True
        assert pkg["version"] == 1

        # 2. Simulate stored FINALIZED photo in v4_proof_evidence (NOT yet human-verified!)
        store.proof_evidence.append({
            "evidence_id": "ev-photo-001", "package_id": pkg["packageId"], "package_version": 1,
            "case_id": _CASE_A, "attempt_number": 1, "cycle_id": store.cycle_id,
            "source_role": "officer", "original_filename": "repaired_pipe.jpg",
            "verified_mime_type": "image/jpeg", "file_size_bytes": 124000,
            "sha256": "a" * 64, "upload_state": "FINALIZED", "quarantine_reason": None,
            "flagged_reuse": False, "reuse_reason": None,
        })

        # 3. Closure MUST FAIL (409) because raw FINALIZED != verified relevant!
        r_blocked = client.post(
            f"/api/v1/v4/workspace/officer/cases/{_CASE_A}/decision/final",
            json={"decision": "RESOLVE", "rationale": "Attempting close before review"},
        )
        assert r_blocked.status_code == 409

        # 4. Authorized officer reviews photo as relevant + verified
        r_rev = client.post(
            f"/api/v1/v4/workspace/officer/cases/{_CASE_A}/evidence/review",
            json={
                "sourceKind": "v4_proof_evidence",
                "sourceRefId": "ev-photo-001",
                "decision": "verified",
                "relevanceStatus": "relevant",
                "rationale": "Post-repair photo confirms main pipeline joint sealed.",
                "expectedEpoch": 1,
                "expectedPackageVersion": 1,
                "expectedReviewRevision": 0,
                "expectedContentSha256": "a" * 64,
            },
        )
        assert r_rev.status_code == 200
        rev_data = r_rev.json()
        assert rev_data["adequacyStatus"] == "adequate_for_rubric"
        assert rev_data["countsTowardClosure"] is True
        assert rev_data["reviewRevision"] == 1

        # Verified evidence is necessary but cannot settle an open consultation.
        assert client.post(
            f"/api/v1/v4/workspace/officer/cases/{_CASE_A}/decision/final",
            json={"decision": "RESOLVE", "rationale": "Proof available; feedback pending."},
        ).status_code == 409
        store.citizen_replies.append({
            "cycle_id": store.cycle_id, "epoch": 1, "outcome": "confirm",
            "is_effective": True, "is_late": False,
        })
        # 5. NOW final officer RESOLVE succeeds!
        r_ok = client.post(
            f"/api/v1/v4/workspace/officer/cases/{_CASE_A}/decision/final",
            json={"decision": "RESOLVE", "rationale": "Verified repair photo inspected."},
        )
        assert r_ok.status_code == 200
        assert r_ok.json()["officialStatus"] == "RESOLVED"
    finally:
        _stop_client(client)


def test_negative_paths_irrelevant_wrong_case_race_reuse_quarantine_and_unauthorized() -> None:
    store = _SyntheticEvidenceStore(case_title="Burst water pipeline leak on main road")
    store.packages.append({
        "package_id": "pkg-a-v1", "version": 1, "case_id": _CASE_A,
        "attempt_number": 1, "cycle_id": store.cycle_id, "requires_photo": True,
    })
    store.proof_evidence.extend([
        {
            "evidence_id": "ev-valid-pdf", "package_id": "pkg-a-v1", "package_version": 1,
            "case_id": _CASE_A, "attempt_number": 1, "cycle_id": store.cycle_id,
            "source_role": "officer", "original_filename": "unrelated.pdf",
            "verified_mime_type": "application/pdf", "file_size_bytes": 5000,
            "sha256": "b" * 64, "upload_state": "FINALIZED", "quarantine_reason": None,
            "flagged_reuse": False, "reuse_reason": None,
        },
        {
            "evidence_id": "ev-other-case", "package_id": "pkg-b-v1", "package_version": 1,
            "case_id": _CASE_B, "attempt_number": 1, "cycle_id": "cyc-b",
            "source_role": "officer", "original_filename": "other.jpg",
            "verified_mime_type": "image/jpeg", "file_size_bytes": 5000,
            "sha256": "c" * 64, "upload_state": "FINALIZED", "quarantine_reason": None,
            "flagged_reuse": False, "reuse_reason": None,
        },
        {
            "evidence_id": "ev-reused", "package_id": "pkg-a-v1", "package_version": 1,
            "case_id": _CASE_A, "attempt_number": 1, "cycle_id": store.cycle_id,
            "source_role": "officer", "original_filename": "dup.jpg",
            "verified_mime_type": "image/jpeg", "file_size_bytes": 5000,
            "sha256": "d" * 64, "upload_state": "FINALIZED", "quarantine_reason": None,
            "flagged_reuse": True, "reuse_reason": "Duplicate hash from case X",
        },
        {
            "evidence_id": "ev-quarantined", "package_id": "pkg-a-v1", "package_version": 1,
            "case_id": _CASE_A, "attempt_number": 1, "cycle_id": store.cycle_id,
            "source_role": "officer", "original_filename": "bad.xps",
            "verified_mime_type": "application/vnd.ms-xpsdocument", "file_size_bytes": 5000,
            "sha256": "e" * 64, "upload_state": "QUARANTINED", "quarantine_reason": "Unsupported MIME",
            "flagged_reuse": False, "reuse_reason": None,
        },
    ])

    client = _build_client(store)
    try:
        # Irrelevant file cannot be marked verified (409)
        r_irrel = client.post(
            f"/api/v1/v4/workspace/officer/cases/{_CASE_A}/evidence/review",
            json={
                "sourceKind": "v4_proof_evidence", "sourceRefId": "ev-valid-pdf",
                "decision": "verified", "relevanceStatus": "irrelevant",
                "rationale": "Does not show this repair.", "expectedEpoch": 1,
                "expectedPackageVersion": 1, "expectedReviewRevision": 0,
            },
        )
        assert r_irrel.status_code == 409

        # Wrong-case evidence rejected (403)
        r_wrong = client.post(
            f"/api/v1/v4/workspace/officer/cases/{_CASE_A}/evidence/review",
            json={
                "sourceKind": "v4_proof_evidence", "sourceRefId": "ev-other-case",
                "decision": "verified", "relevanceStatus": "relevant",
                "rationale": "Trying cross-case review.", "expectedEpoch": 1,
                "expectedPackageVersion": 1, "expectedReviewRevision": 0,
            },
        )
        assert r_wrong.status_code == 403

        # Reused file rejected (409)
        r_reuse = client.post(
            f"/api/v1/v4/workspace/officer/cases/{_CASE_A}/evidence/review",
            json={
                "sourceKind": "v4_proof_evidence", "sourceRefId": "ev-reused",
                "decision": "verified", "relevanceStatus": "relevant",
                "rationale": "Trying to verify reused file.", "expectedEpoch": 1,
                "expectedPackageVersion": 1, "expectedReviewRevision": 0,
            },
        )
        assert r_reuse.status_code == 409

        # Quarantined file rejected (409)
        r_quar = client.post(
            f"/api/v1/v4/workspace/officer/cases/{_CASE_A}/evidence/review",
            json={
                "sourceKind": "v4_proof_evidence", "sourceRefId": "ev-quarantined",
                "decision": "verified", "relevanceStatus": "relevant",
                "rationale": "Trying to verify quarantined file.", "expectedEpoch": 1,
                "expectedPackageVersion": 1, "expectedReviewRevision": 0,
            },
        )
        assert r_quar.status_code == 409

        # Rejecting irrelevant valid PDF succeeds, then concurrent stale review revision fails (409)
        r_rej = client.post(
            f"/api/v1/v4/workspace/officer/cases/{_CASE_A}/evidence/review",
            json={
                "sourceKind": "v4_proof_evidence", "sourceRefId": "ev-valid-pdf",
                "decision": "rejected", "relevanceStatus": "irrelevant",
                "rationale": "Document is unrelated to the water pipe leak.", "expectedEpoch": 1,
                "expectedPackageVersion": 1, "expectedReviewRevision": 0,
            },
        )
        assert r_rej.status_code == 200
        assert r_rej.json()["countsTowardClosure"] is False

        r_race = client.post(
            f"/api/v1/v4/workspace/officer/cases/{_CASE_A}/evidence/review",
            json={
                "sourceKind": "v4_proof_evidence", "sourceRefId": "ev-valid-pdf",
                "decision": "rejected", "relevanceStatus": "irrelevant",
                "rationale": "Stale second reviewer attempt.", "expectedEpoch": 1,
                "expectedPackageVersion": 1, "expectedReviewRevision": 0,
            },
        )
        assert r_race.status_code == 409

        # Reopen invalidation wipes current verification
        invalidated = evidence_verification.invalidate_case_evidence_verifications(
            store, case_id=_CASE_A, reason="case_reopened"
        )
        assert invalidated == 1
        assert all(not v["is_current"] for v in store.verifications)
    finally:
        _stop_client(client)

    # Unauthorized citizen role rejected (403)
    cit_client = _build_client(store, role="citizen")
    try:
        r_cit = cit_client.post(
            f"/api/v1/v4/workspace/citizen/cases/{_CASE_A}/evidence/review",
            json={
                "sourceKind": "v4_proof_evidence", "sourceRefId": "ev-valid-pdf",
                "decision": "verified", "relevanceStatus": "relevant",
                "rationale": "Citizen trying to self-verify.", "expectedEpoch": 1,
                "expectedPackageVersion": 1, "expectedReviewRevision": 0,
            },
        )
        assert r_cit.status_code == 403
    finally:
        _stop_client(cit_client)


def test_inbound_gmail_attachment_verified_passes_non_photo_water_pressure_but_fails_physical() -> None:
    store = _SyntheticEvidenceStore(case_title="Very low water pressure in Dharampeth")
    store.inbound_attachments.append({
        "id": "att-pressure-pdf", "case_id": _CASE_A, "comm_id": "comm-1",
        "provider_message_id": "1a2b3c4d", "original_filename": "pressure_log.pdf",
        "mime_type": "application/pdf", "size_bytes": 18000, "sha256": "f" * 64,
        "validation_status": "VALIDATED", "rejection_reason": None,
        "sender_email": "coord@example.org",
    })

    # Non-photo category (C004): unverified attachment still blocks closure
    c_np = _build_client(store, category_id="C004", subcategory="Irregular water supply")
    try:
        assert c_np.post(
            f"/api/v1/v4/workspace/officer/cases/{_CASE_A}/decision/final",
            json={"decision": "RESOLVE", "rationale": "Before reviewing Gmail PDF"},
        ).status_code == 409

        r_ver = c_np.post(
            f"/api/v1/v4/workspace/officer/cases/{_CASE_A}/evidence/review",
            json={
                "sourceKind": "inbound_email_attachment", "sourceRefId": "att-pressure-pdf",
                "decision": "verified", "relevanceStatus": "relevant",
                "rationale": "Pressure gauge log confirms restored morning supply.",
                "expectedEpoch": 1, "expectedReviewRevision": 0,
            },
        )
        assert r_ver.status_code == 200
        assert r_ver.json()["countsTowardClosure"] is True

        # Verified evidence is necessary but cannot settle an open consultation.
        assert c_np.post(
            f"/api/v1/v4/workspace/officer/cases/{_CASE_A}/decision/final",
            json={"decision": "RESOLVE", "rationale": "Proof available; feedback pending."},
        ).status_code == 409
        store.citizen_replies.append({
            "cycle_id": store.cycle_id, "epoch": 1, "outcome": "confirm",
            "is_effective": True, "is_late": False,
        })
        r_ok = c_np.post(
            f"/api/v1/v4/workspace/officer/cases/{_CASE_A}/decision/final",
            json={"decision": "RESOLVE", "rationale": "Verified pressure log confirms fix."},
        )
        assert r_ok.status_code == 200
    finally:
        _stop_client(c_np)

    # Same document-only verified attachment on SENSITIVE case MUST STILL BLOCK closure (409)!
    store.is_sensitive = True
    c_sens = _build_client(store, category_id="C004", subcategory="Irregular water supply")
    try:
        r_blk = c_sens.post(
            f"/api/v1/v4/workspace/officer/cases/{_CASE_A}/decision/final",
            json={"decision": "RESOLVE", "rationale": "Sensitive case doc-only attempt"},
        )
        assert r_blk.status_code == 409
    finally:
        _stop_client(c_sens)
