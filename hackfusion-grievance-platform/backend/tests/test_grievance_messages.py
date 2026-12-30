"""Exercise the actual outbound payloads with synthetic references and no provider calls."""

import base64
from email import policy
from email.parser import BytesParser
from unittest.mock import MagicMock, patch
from uuid import uuid4

import pytest
from fastapi import HTTPException

from app.core.config import Settings
from app.features.communications.recipient_resolver import ResolvedDispatchDecision
from app.features.communications.schemas import ResolveDispatchRequest
from app.features.communications.service import CommunicationOrchestrationService
from app.features.department_ai.gmail_client import build_rfc2822_raw_email
from app.features.grievance_messages import (
    citizen_message,
    grievance_url,
    map_url,
    render_email,
    template_detail,
)
from app.features.v4_investigation.field_dispatch import ServicePin
from app.features.v4_workspace.lifecycle_service import _check_message_pin
from app.features.whatsapp import repository as wa

BASE = "https://portal.example.org/app/"
REF = "LS-2026-124"
PAGE = f"{BASE}portal/grievances/{REF}"
PIN = ServicePin(19.15, 77.32, 15)


def test_inspection_gmail_mime_keeps_plain_text_and_only_encodes_markup():
    text = f"FIELD INSPECTION\n<svg onload=alert(1)>\nPriority  HIGH\nSERVICE LOCATION\n{PIN.label}"
    raw = build_rfc2822_raw_email(
        inspection=True,
        from_email="dept@example.org",
        to_email="team@example.org",
        subject=f"[{REF}] <test>",
        body_text=text,
        rfc822_message_id="<case@example.org>",
    )
    msg = BytesParser(policy=policy.default).parsebytes(base64.urlsafe_b64decode(raw))
    assert msg.get_content_type() == "multipart/alternative"
    assert msg.get_body(("plain",)).get_content().strip() == text
    html = msg.get_body(("html",)).get_content()
    assert "<svg" not in html and "&lt;svg" in html and "&lt;test&gt;" in html
    assert "<table" in html and 'bgcolor="#12354b"' in html
    assert PIN.url.replace("&", "&amp;") in html and "Open in Google Maps" in html


def test_citizen_link_is_case_specific_and_not_a_map():
    assert grievance_url(BASE, "LS 12/#?") == BASE + "portal/grievances/LS%2012%2F%23%3F"
    text = citizen_message("Status update", PAGE)
    html = render_email(f"[{REF}] Status", text, citizen_link=PAGE)
    assert html.count(PAGE) == 1 and "Open in Google Maps" not in html
    assert "View your grievance" in html and "Field operations" not in html
    for invalid in ("javascript:alert(1)", "https://a@b", "https://a?url=bad"):
        with pytest.raises(ValueError):
            grievance_url(invalid, REF)


@pytest.mark.parametrize("lang", ["en", "hi", "mr"])
def test_queued_feedback_and_milestone_use_case_page(lang):
    s = Settings(_env_file=None, whatsapp_enabled=True, public_app_base_url=BASE)
    conn = MagicMock()
    row = ("+12025550123", True, True, lang, True)
    conn.execute.return_value.fetchone.side_effect = [row, ("user", "dept", *row), (2,)]
    common = dict(grievance_id=str(uuid4()), tracking_ref=REF, case_version=1)
    with patch.object(
        wa, "reserve_outbound_whatsapp_in_tx", return_value=("reserved", "stub")
    ) as reserve:
        wa.enqueue_citizen_verification_whatsapp_if_enabled_in_tx(
            conn,
            s,
            **common,
            department_id="dept",
            citizen_user_id="user",
            cycle_id="cycle",
            issue_short="Water supply",
            deadline_label="2027-01-15",
            workflow_epoch=2,
        )
        wa.enqueue_milestone_whatsapp_if_enabled_in_tx(
            conn, s, **common, status_history_id="history", to_status="IN_PROGRESS"
        )
        assert reserve.call_count == 2
        for call in reserve.call_args_list:
            assert call.kwargs["body_text"].endswith(PAGE)
            assert call.kwargs["template_variables"]["2"].endswith(PAGE)
            assert "maps" not in call.kwargs["body_text"]
        assert reserve.call_args_list[0].kwargs["template_variables"]["4"] == "cycle"


def test_no_truncated_template_url_or_stale_pin():
    for size in (0, 60, 180, 350):
        value = template_detail("Proof " * size, PIN.url)
        assert len(value) <= 180 and value.endswith(PIN.url)
    with pytest.raises(ValueError):
        template_detail("case", BASE + "x" * 190)
    with pytest.raises(ValueError):
        map_url(91, 0)
    _check_message_pin(PIN.label, PIN)
    for changed in (None, ServicePin(12, 75, None)):
        with pytest.raises(HTTPException) as e:
            _check_message_pin(PIN.label, changed)
        assert e.value.status_code == 409


def test_n8n_resolver_scopes_links_to_allowed_recipient():
    s = Settings(_env_file=None, public_app_base_url=BASE)
    resolver = MagicMock()
    service = CommunicationOrchestrationService(s, resolver=resolver)
    for allowed in (False, True):
        resolver.resolve_citizen.return_value = ResolvedDispatchDecision(
            allowed=allowed, audience="citizen", channel="email", tracking_ref=REF
        )
        result = service.resolve_dispatch(
            ResolveDispatchRequest(audience="citizen", channel="email", grievance_id=str(uuid4()))
        )
        assert result.action_links == ({"grievance": PAGE} if allowed else {})
    for protected in (False, True):
        resolver.resolve_field_delegate.return_value = ResolvedDispatchDecision(
            allowed=True,
            audience="field_delegate",
            channel="email",
            tracking_ref=REF,
            site_url=PIN.url,
            identity_hiding=protected,
        )
        result = service.resolve_dispatch(
            ResolveDispatchRequest(
                audience="field_delegate", channel="email", delegation_id=str(uuid4())
            )
        )
        assert result.action_links == ({} if protected else {"map": PIN.url})
