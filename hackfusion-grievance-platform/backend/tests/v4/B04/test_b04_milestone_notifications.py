"""B04 tests covering G12/G17, idempotency, frozen template rev, opt-out, and uncertain sync."""

from __future__ import annotations

from datetime import datetime

from app.features.v4_notices import (
    ChannelDeliveryResult,
    MilestoneNoticeIntent,
    MilestoneNotificationService,
    render_milestone_message,
)
from contracts.v4 import VirtualClock


class _FakeAdapter:
    def __init__(
        self,
        result: ChannelDeliveryResult,
        reconciled: ChannelDeliveryResult | None = None,
    ) -> None:
        self.result = result
        self.reconciled = reconciled
        self.send_count = 0

    def send(
        self,
        *,
        logical_notice_id: str,
        channel: str,
        audience_key: str,
        rendered_message: str,
    ) -> ChannelDeliveryResult:
        self.send_count += 1
        return self.result

    def reconcile(self, *, logical_notice_id: str) -> ChannelDeliveryResult | None:
        return self.reconciled


def test_trilingual_templates_and_partial_restoration_separation() -> None:
    for lang in ("en", "hi", "mr"):
        intent = MilestoneNoticeIntent(
            event_id="evt-1",
            case_id="case-1",
            tracking_ref="LS-SIM-W02Z",
            milestone="consultation",
            recipient_key="citizen-owner-1",
            recipient_role="citizen_owner",
            channel="in_app",
            language=lang,  # type: ignore[arg-type]
            due_label="2027-01-01",
            partial_incident_recipient_unresolved=True,
        )
        msg = render_milestone_message(intent)
        assert "LS-SIM-W02Z" in msg
        if lang == "en":
            assert "Repair reported • please verify" in msg
            assert "remains unresolved" in msg


def test_idempotent_replay_freezes_template_revision_and_distinct_sent_vs_delivered() -> None:
    clock = VirtualClock()
    adapter = _FakeAdapter(ChannelDeliveryResult(status="sent"))
    svc = MilestoneNotificationService(adapter, clock=clock.now)

    intent = MilestoneNoticeIntent(
        event_id="evt-consult-1",
        case_id="case-1",
        tracking_ref="LS-SIM-1",
        cycle_id="cyc-1",
        milestone="consultation",
        recipient_key="citizen-1",
        recipient_role="citizen_owner",
        channel="email",
        template_revision="v4-notice-tpl-1.0.0",
    )
    r1 = svc.dispatch_intent(intent)
    # Replay with a newer template revision must return the original frozen receipt.
    r2 = svc.dispatch_intent(intent.model_copy(update={"template_revision": "v4-notice-tpl-2.0.0"}))
    assert adapter.send_count == 1
    assert r1.receipt_status == "sent"
    assert r1.delivered_at is None
    assert r2.template_revision == "v4-notice-tpl-1.0.0"
    assert r2.action_id == r1.action_id


def test_opt_out_uncommitted_event_and_uncertain_reconciliation() -> None:
    clock = VirtualClock()
    delivered_ts: datetime = clock.now()
    adapter = _FakeAdapter(
        ChannelDeliveryResult(status="uncertain", error_class="TIMEOUT_AFTER_SUBMIT"),
        reconciled=ChannelDeliveryResult(status="delivered", delivered_at=delivered_ts),
    )
    svc = MilestoneNotificationService(adapter, clock=clock.now)

    # Opted out external channel is suppressed while in_app succeeds
    sup = svc.dispatch_intent(
        MilestoneNoticeIntent(
            event_id="evt-opt",
            case_id="case-2",
            tracking_ref="LS-SIM-2",
            milestone="decision",
            recipient_key="citizen-optout",
            recipient_role="citizen_owner",
            channel="email",
            opted_in=False,
        )
    )
    assert sup.receipt_status == "suppressed"
    assert adapter.send_count == 0

    in_app = svc.dispatch_intent(
        MilestoneNoticeIntent(
            event_id="evt-opt",
            case_id="case-2",
            tracking_ref="LS-SIM-2",
            milestone="decision",
            recipient_key="citizen-optout",
            recipient_role="citizen_owner",
            channel="in_app",
            opted_in=False,
        )
    )
    assert in_app.receipt_status == "delivered"

    # Uncommitted transition never alerts officer
    uncomm = svc.dispatch_intent(
        MilestoneNoticeIntent(
            event_id="evt-uncomm",
            case_id="case-3",
            tracking_ref="LS-SIM-3",
            milestone="assignment",
            recipient_key="officer-1",
            recipient_role="assigned_officer",
            channel="in_app",
            canonical_committed=False,
        )
    )
    assert uncomm.receipt_status == "queued"

    # Uncertain receipt reconciles without resending
    unc = svc.dispatch_intent(
        MilestoneNoticeIntent(
            event_id="evt-unc",
            case_id="case-4",
            tracking_ref="LS-SIM-4",
            milestone="consultation",
            recipient_key="citizen-4",
            recipient_role="citizen_owner",
            channel="email",
        )
    )
    assert unc.receipt_status == "uncertain"
    rec = svc.reconcile_uncertain(unc.logical_notice_id)
    assert rec.receipt_status == "delivered"
    assert rec.delivered_at == delivered_ts
    assert adapter.send_count == 1
