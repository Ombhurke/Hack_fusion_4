"""B09b Employee Policy Studio tests (presets, validation, publish authority, rollback)."""

from __future__ import annotations

import pytest

from app.features.v4_studio import EmployeePolicyStudioService
from contracts.v4 import ContractRejectionError, VirtualClock


def test_presets_validation_publish_authorization_and_rollback() -> None:
    clock = VirtualClock()
    svc = EmployeePolicyStudioService(clock=clock.now)

    d002 = svc.get_preset("D002")
    assert d002.photo_required is False
    assert svc.validate(d002).valid is True

    bad = d002.model_copy(update={"model_name": "unsupported-model-x"})
    assert svc.validate(bad).valid is False

    sim = svc.simulate(d002)
    assert sim["simulated"] is True
    assert sim["is_production_effect"] is False
    assert sim["sensitive_auto_close_blocked"] is True

    with pytest.raises(ContractRejectionError) as exc_role:
        svc.publish(d002, actor_id="off-1", actor_role="officer")
    assert exc_role.value.code == "POLICY_RESTRICTED"

    v1 = svc.publish(d002, actor_id="adm-1", actor_role="platform_admin")
    v2 = svc.publish(
        d002.model_copy(update={"consultation_days": 10}),
        actor_id="adm-1",
        actor_role="platform_admin",
    )
    assert v1.version == 1
    assert v2.version == 2
    assert svc.get_active("D002") == v2

    rolled = svc.rollback(
        department_code="D002",
        target_revision_id=v1.revision_id,
        actor_role="platform_admin",
    )
    assert rolled.revision_id == v1.revision_id
    assert rolled.status == "ACTIVE"
    assert len(svc.list_revisions("D002")) == 2
