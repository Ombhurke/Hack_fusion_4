from unittest.mock import MagicMock
from uuid import uuid4

import pytest
from fastapi import HTTPException

from app.features.department_ai.phase4_approval_repository import _Phase4ApprovalRepoMixin
from app.features.department_ai.phase4_work_repository import _Phase4WorkRepoMixin


class ScopedRepo(_Phase4WorkRepoMixin, _Phase4ApprovalRepoMixin):
    def __init__(self, case):
        self._settings = None
        self._require_staff = MagicMock()
        self._open_rls = MagicMock()
        self.query = self._open_rls.return_value.__enter__.return_value.execute
        self.query.return_value.fetchone.return_value = case
        self.query.return_value.fetchall.return_value = []


def test_unknown_case_never_falls_back_to_recent_activity():
    repo = ScopedRepo(None)
    with pytest.raises(HTTPException) as exc:
        repo.get_staff_overview(uuid4(), grievance_ref_or_id="LS-UNKNOWN")
    assert exc.value.status_code == 404
    assert repo.query.call_count == 1


def test_case_without_assignments_scopes_every_query():
    case = uuid4()
    repo = ScopedRepo((case, 7))
    overview = repo.get_staff_overview(uuid4(), grievance_ref_or_id="LS-CASE")
    assert overview.grievance_version == 7
    assert not overview.runs
    queries = repo.query.call_args_list
    assert len(queries) == 5
    for call in queries[1:]:
        sql, args = call.args
        assert "grievance_id = %s" in sql
        assert args[0] == str(case)
        assert sql.count("%s") == len(args)


def test_text_reference_binds_once_per_query():
    repo = ScopedRepo(None)
    repo.list_assignments_for_actor(uuid4(), grievance_ref_or_id="LS-CASE")
    repo.list_approvals(uuid4(), grievance_ref_or_id="LS-CASE")
    for call in repo.query.call_args_list:
        sql, args = call.args
        assert sql.count("%s") == len(args) == 1
        assert args == ("LS-CASE",)


@pytest.mark.parametrize(
    ("missing", "foreign", "version", "status"),
    [(True, False, 7, 422), (False, True, 7, 404), (False, False, 6, 409)],
)
def test_invalid_continuation_never_executes(missing, foreign, version, status):
    from app.features.department_ai.agent_ops_routes import (
        DispatchContinuationRequest,
        dispatch_investigation_continuation,
    )

    case, work = uuid4(), uuid4()
    svc = MagicMock()
    overview = svc.get_overview.return_value
    record = MagicMock()
    record.work_item.id = work
    record.work_item.grievance_id = uuid4() if foreign else case
    overview.work_items = [record]
    overview.grievance_version = 7
    payload = DispatchContinuationRequest(
        grievance_id=str(case),
        event_id=str(uuid4()),
        trigger="new_evidence",
        previous_version=5,
        current_version=version,
        work_item_id=None if missing else work,
    )
    actor = MagicMock()
    with pytest.raises(HTTPException) as exc:
        dispatch_investigation_continuation(payload, actor, svc)
    assert exc.value.status_code == status
    svc.get_overview.assert_called_once_with(actor, grievance_ref_or_id=str(case))
