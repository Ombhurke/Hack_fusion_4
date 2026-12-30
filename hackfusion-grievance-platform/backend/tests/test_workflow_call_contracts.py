"""The workflow must not crash on a call that does not fit the function or object it uses.

Each case here once failed at run time only: tests replaced the loader or gateway that held the bug.
"""

from __future__ import annotations

import ast
import importlib
import inspect
import io
import uuid
from contextlib import contextmanager
from datetime import UTC, datetime
from pathlib import Path
from types import SimpleNamespace

import pytest
from PIL import Image

from app.core.auth import AuthenticatedCitizen
from app.core.config import Settings
from app.features.versioned_policy.contracts import PolicySnapshotDescriptor

APP = Path(__file__).resolve().parents[1] / "app"


def _imports(tree: ast.AST) -> dict[str, object]:
    found: dict[str, object] = {}
    for node in ast.walk(tree):
        if isinstance(node, ast.ImportFrom) and (node.module or "").startswith("app."):
            module = importlib.import_module(node.module or "")
            for alias in node.names:
                target = getattr(module, alias.name, None)
                if target is None:
                    try:
                        target = importlib.import_module(f"{node.module}.{alias.name}")
                    except ModuleNotFoundError:
                        continue
                found[alias.asname or alias.name] = target
    return found


def _misfit(call: ast.Call, names: dict[str, object]) -> str | None:
    func = call.func
    if isinstance(func, ast.Name):
        target = names.get(func.id)
    elif isinstance(func, ast.Attribute) and isinstance(func.value, ast.Name):
        owner = names.get(func.value.id)
        target = getattr(owner, func.attr, None) if inspect.ismodule(owner) else None
    else:
        return None
    if not inspect.isfunction(target):
        return None
    if any(isinstance(a, ast.Starred) for a in call.args) or any(
        k.arg is None for k in call.keywords
    ):
        return None
    try:
        inspect.signature(target).bind(*call.args, **{str(k.arg): k.value for k in call.keywords})
    except TypeError as exc:
        return f"{target.__name__}: {exc}"
    return None


def test_every_call_fits_the_function_it_calls() -> None:
    problems = []
    for path in sorted(APP.rglob("*.py")):
        tree = ast.parse(path.read_text(encoding="utf-8"))
        names = _imports(tree)
        for node in ast.walk(tree):
            if isinstance(node, ast.Call) and (problem := _misfit(node, names)):
                problems.append(f"{path.relative_to(APP)}:{node.lineno} {problem}")
    assert problems == []


def _active_policy() -> PolicySnapshotDescriptor:
    return PolicySnapshotDescriptor.model_construct(version_tag="V4", is_active=True)


class _Rows:
    def __init__(self, row: tuple | None = None) -> None:
        self._row = row

    def fetchone(self) -> tuple | None:
        return self._row

    def fetchall(self) -> list[tuple]:
        return [self._row] if self._row else []


def test_dispatch_step_survives_a_contractor_who_did_not_reply(monkeypatch) -> None:
    """The timer wake uses the real loader, which reads the active policy version."""
    from app.features.v4_investigation import service
    from app.features.v4_runtime import get_v4_worker_handler
    from app.features.work_orders import policy_incident_adapter
    from app.features.work_orders import service as work_orders

    grievance, department, thread = (uuid.uuid4() for _ in range(3))

    class Conn:
        def execute(self, sql: str, params: object = None) -> _Rows:
            if "FROM app.grievances g" in sql:
                return _Rows(
                    (
                        str(grievance),
                        str(department),
                        None,
                        "LS-TEST",
                        3,
                        "Leak",
                        False,
                        False,
                        "C001",
                    )
                )
            return _Rows()

    @contextmanager
    def tx():
        yield Conn()

    monkeypatch.setattr(
        policy_incident_adapter,
        "load_active_policy_pointer_safely",
        lambda _c: (_active_policy(), None),
    )
    monkeypatch.setattr(work_orders, "eligible_coordination_contacts_in_tx", lambda *a, **k: [])
    seen: dict[str, object] = {}
    from app.features.department_ai import employee_comm_orchestrator as orchestrator

    build = orchestrator.build_employee_communication_proposal
    monkeypatch.setattr(
        orchestrator,
        "build_employee_communication_proposal",
        lambda *a, **k: seen.update(k) or build(*a, **k),
    )
    monkeypatch.setattr(
        "app.features.specialists.runtime_bridge.persist_specialist_audit_event",
        lambda *a, **k: None,
    )
    service.register_default_v4_a07_dispatch_prep_handler(
        Settings(_env_file=None, database_url=None), graph_revision="test-a07", tx_factory=tx
    )
    handler = get_v4_worker_handler("test-a07")
    assert handler is not None
    outcome = handler(
        SimpleNamespace(
            job=SimpleNamespace(checkpoint_cursor=None, payload={}, case_id=str(grievance)),
            thread=SimpleNamespace(
                thread_id=thread,
                grievance_id=grievance,
                case_id=str(grievance),
                epoch=1,
                checkpoint_cursor="a07:AWAITING_FIELD_RESPONSE",
                checkpoint_payload={},
            ),
        )
    )
    assert seen["policy_version"] == "V4"
    assert outcome.outcome_kind == "WAIT"
    assert outcome.checkpoint_payload["automatic_send_executed"] is False


def _photo() -> bytes:
    out = io.BytesIO()
    Image.new("RGB", (40, 30), "white").save(out, "JPEG")
    return out.getvalue()


def test_contractor_photo_is_checked_stored_and_queued_for_review(monkeypatch) -> None:
    from app.features.contractor_automation import service

    assignment, grievance = uuid.uuid4(), uuid.uuid4()
    officer = AuthenticatedCitizen(user_id=uuid.uuid4(), email="officer@synthetic.invalid")
    stored: list[dict[str, object]] = []

    class Conn:
        def execute(self, sql: str, params: tuple = ()) -> _Rows:
            if "FROM app.contractor_assignments a" in sql:
                return _Rows(
                    (
                        assignment,
                        grievance,
                        uuid.uuid4(),
                        "IN_PROGRESS",
                        "x",
                        "LS-TEST",
                        "IN_PROGRESS",
                        None,
                    )
                )
            if "INSERT INTO app.contractor_completion_evidence" in sql:
                name, mime, size, sha, lat, lon, source, notes = params[4:12]
                now = datetime.now(UTC)
                return _Rows(
                    (
                        uuid.uuid4(),
                        assignment,
                        grievance,
                        name,
                        mime,
                        size,
                        sha,
                        lat,
                        lon,
                        source,
                        notes,
                        "PENDING_REVIEW",
                        None,
                        None,
                        now,
                    )
                )
            return _Rows()

    @contextmanager
    def tx(*_a, **_k):
        yield Conn()

    def upload(*, settings, bucket, object_key, data, content_type) -> None:
        stored.append({"key": object_key, "type": content_type, "size": len(data)})

    monkeypatch.setattr(service, "open_rls_transaction", tx)
    monkeypatch.setattr(service, "open_backend_service_transaction", tx)
    monkeypatch.setattr(service, "upload_storage_object_server_side", upload)
    monkeypatch.setattr(service, "_authorize_dept_jurisdiction", lambda *_a: "officer")
    monkeypatch.setattr(service, "record_audit_event", lambda *_a, **_k: None)

    def send(raw: bytes, name: str = "done.jpg"):
        return service.upload_completion_evidence(
            assignment_id=assignment,
            filename=name,
            content_type="image/jpeg",
            raw_bytes=raw,
            completion_notes="Repaired",
            device_latitude=19.15,
            device_longitude=77.3,
            settings=Settings(_env_file=None, database_url=None),
            actor=officer,
        )

    item = send(_photo())
    assert item.verification_status == "PENDING_REVIEW"
    assert len(stored) == 1 and str(grievance) in str(stored[0]["key"])

    with pytest.raises(service.HTTPException) as refused:
        send(b"not a photo")
    assert refused.value.status_code == 422
    assert len(stored) == 1
