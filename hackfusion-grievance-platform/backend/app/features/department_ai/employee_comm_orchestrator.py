"""Unified Department AI Employee communication orchestration & channel blocker evaluation.

Single authorized, case-scoped decision layer reused across Email, Meta WhatsApp, and
ElevenLabs/Twilio Voice. Never invents contacts, never sends without officer approval and
fresh policy/version/epoch/consent fences, and never requires Gmail for WhatsApp-only.
"""

from __future__ import annotations

import hashlib
import json
import uuid
from dataclasses import dataclass, field
from datetime import UTC, datetime
from typing import Any, Literal

from app.core.config import Settings
from app.features.contractor_automation.transports import normalize_e164_phone
from app.features.operations_intelligence.controls import is_channel_blocked
from app.features.work_orders.policy_incident_adapter import resolve_server_lab_mock_mode
from app.features.work_orders.unified_binding import (
    CommunicationCommand,
    evaluate_pre_dispatch_fences,
)

ChannelKind = Literal["email", "whatsapp", "voice"]
VoiceTransportMode = Literal["browser_citizen", "outbound_pstn_paid"]
VoiceObjectiveKind = Literal["clarification", "resolution_verification", "contractor_followup"]


@dataclass(frozen=True)
class CommunicationBlocker:
    channel: str
    code: str
    detail: str
    actionable_next_step: str


@dataclass(frozen=True)
class ApprovedDirectoryContact:
    contact_id: str
    contact_version: str
    full_name: str
    department_id: str
    jurisdiction_id: str | None
    is_active: bool
    email: str | None = None
    whatsapp_phone: str | None = None
    whatsapp_phone_valid: bool = False
    whatsapp_opt_in_status: str = "unknown"
    allowed_channels: tuple[str, ...] = ("email",)
    preferred_channel: str = "email"
    voice_consent_confirmed: bool = False


@dataclass(frozen=True)
class ContactSelectionResult:
    selected: ApprovedDirectoryContact | None
    available_channels: tuple[ChannelKind, ...]
    blocked_channels: dict[ChannelKind, tuple[CommunicationBlocker, ...]]
    blockers: tuple[CommunicationBlocker, ...]


@dataclass(frozen=True)
class VoiceChannelGateDecision:
    allowed: bool
    transport: VoiceTransportMode
    budget_pool: Literal["browser_session", "paid_pstn_daily_cap"]
    requires_officer_approval: bool
    blockers: tuple[CommunicationBlocker, ...] = ()


@dataclass(frozen=True)
class EmployeeCommunicationProposal:
    proposal_id: str
    initiated_by: Literal["department_ai_employee"]
    grievance_id: str
    tracking_ref: str
    case_version: int
    workflow_epoch: int
    policy_version: str
    work_order_task_id: str | None
    work_order_revision: int | None
    contact_id: str | None
    contact_version: str | None
    selected_channels: tuple[ChannelKind, ...]
    subject: str
    body_text: str
    content_digest: str
    voice_objective: VoiceObjectiveKind | None
    voice_cycle_id: str | None
    sensitive_or_identity_hiding: bool
    requires_officer_approval: Literal[True]
    auto_execute: Literal[False]
    allowed_to_queue: bool
    blockers: tuple[CommunicationBlocker, ...] = field(default_factory=tuple)


def compute_communication_content_digest(
    *,
    grievance_id: str,
    tracking_ref: str,
    case_version: int,
    workflow_epoch: int,
    policy_version: str,
    work_order_task_id: str | None,
    work_order_revision: int | None,
    contact_id: str | None,
    selected_channels: tuple[str, ...],
    subject: str,
    body_text: str,
    voice_objective: str | None = None,
    voice_cycle_id: str | None = None,
) -> str:
    canonical = json.dumps(
        {
            "grievance_id": grievance_id,
            "tracking_ref": tracking_ref,
            "case_version": int(case_version),
            "workflow_epoch": int(workflow_epoch),
            "policy_version": policy_version,
            "work_order_task_id": work_order_task_id,
            "work_order_revision": work_order_revision,
            "contact_id": contact_id,
            "selected_channels": list(selected_channels),
            "subject": subject.strip(),
            "body_text": body_text.strip(),
            "voice_objective": voice_objective,
            "voice_cycle_id": voice_cycle_id,
        },
        sort_keys=True,
        separators=(",", ":"),
    ).encode("utf-8")
    return hashlib.sha256(canonical).hexdigest()


def validate_voice_channel_gate(
    settings: Settings,
    *,
    transport: VoiceTransportMode,
    voice_consent_confirmed: bool,
    identity_verified: bool,
    case_owner_match: bool,
    opted_out: bool,
    sensitive_or_identity_hiding: bool,
    phone_e164: str | None = None,
    daily_calls_used: int = 0,
) -> VoiceChannelGateDecision:
    """Enforce distinct authorization & budget gates for browser voice vs paid outbound PSTN."""
    blockers: list[CommunicationBlocker] = []
    if not bool(settings.voice_integration_enabled):
        blockers.append(
            CommunicationBlocker(
                channel="voice",
                code="VOICE_INTEGRATION_DISABLED",
                detail="Voice integration is disabled (VOICE_INTEGRATION_ENABLED=false).",
                actionable_next_step="Enable VOICE_INTEGRATION_ENABLED only after configuration and verification.",
            )
        )
    if opted_out:
        blockers.append(
            CommunicationBlocker(
                channel="voice",
                code="VOICE_OPTED_OUT",
                detail="Recipient opted out of voice interactions.",
                actionable_next_step="Use another consented channel or manual officer follow-up.",
            )
        )
    if not voice_consent_confirmed:
        blockers.append(
            CommunicationBlocker(
                channel="voice",
                code="VOICE_CONSENT_REQUIRED",
                detail="Explicit voice consent is missing (WhatsApp opt-in and caller ID do not grant voice consent).",
                actionable_next_step="Capture explicit voice consent before starting a call.",
            )
        )

    if transport == "browser_citizen":
        if not identity_verified or not case_owner_match:
            blockers.append(
                CommunicationBlocker(
                    channel="voice",
                    code="CITIZEN_OWNERSHIP_REQUIRED",
                    detail="Browser voice requires an authenticated citizen who owns this exact case.",
                    actionable_next_step="Sign in as the case owner before starting browser voice.",
                )
            )
        return VoiceChannelGateDecision(
            allowed=not blockers,
            transport=transport,
            budget_pool="browser_session",
            requires_officer_approval=False,
            blockers=tuple(blockers),
        )

    # Paid outbound PSTN call: stricter caps, lab mode, pause, verified E.164, and officer approval.
    if resolve_server_lab_mock_mode(settings):
        blockers.append(
            CommunicationBlocker(
                channel="voice",
                code="LAB_MOCK_ONLY_BLOCKED",
                detail="Strict lab mode blocks live paid outbound PSTN calls.",
                actionable_next_step="Keep outbound voice disabled during lab testing.",
            )
        )
    if not bool(settings.voice_live_calls_enabled):
        blockers.append(
            CommunicationBlocker(
                channel="voice",
                code="VOICE_LIVE_CALLS_DISABLED",
                detail="Paid outbound calls are disabled (VOICE_LIVE_CALLS_ENABLED=false).",
                actionable_next_step="Enable live calls only after explicit admin approval and allowlisting.",
            )
        )
    paused, pause_code = is_channel_blocked(settings, "VOICE")
    if paused:
        blockers.append(
            CommunicationBlocker(
                channel="voice",
                code=pause_code or "CHANNEL_PAUSED",
                detail="Voice channel is paused by Operations controls.",
                actionable_next_step="Resume the Voice channel in Admin -> Operations before dispatching.",
            )
        )
    e164, valid = normalize_e164_phone(phone_e164)
    if not e164 or not valid:
        blockers.append(
            CommunicationBlocker(
                channel="voice",
                code="INVALID_PHONE",
                detail="Recipient has no verified E.164 phone number for outbound calling.",
                actionable_next_step="Verify a valid E.164 number in the approved contact directory.",
            )
        )
    if daily_calls_used >= int(settings.voice_daily_call_cap):
        blockers.append(
            CommunicationBlocker(
                channel="voice",
                code="VOICE_DAILY_CAP_REACHED",
                detail=f"Daily outbound call cap reached ({daily_calls_used}/{settings.voice_daily_call_cap}).",
                actionable_next_step="Wait until the daily window resets or use Email/WhatsApp.",
            )
        )
    if sensitive_or_identity_hiding:
        blockers.append(
            CommunicationBlocker(
                channel="voice",
                code="SENSITIVE_MANDATORY_OFFICER_REVIEW",
                detail="Sensitive/identity-hiding case requires explicit human officer review before outreach.",
                actionable_next_step="Route outreach through officer review without revealing protected identity.",
            )
        )
    return VoiceChannelGateDecision(
        allowed=not blockers,
        transport=transport,
        budget_pool="paid_pstn_daily_cap",
        requires_officer_approval=True,
        blockers=tuple(blockers),
    )


def select_approved_department_contact(
    settings: Settings,
    *,
    contacts: list[ApprovedDirectoryContact],
    department_id: str,
    jurisdiction_id: str | None,
    requested_contact_id: str | None = None,
    requested_channels: tuple[ChannelKind, ...] = ("whatsapp",),
    email_provider_ready: bool = False,
    whatsapp_window_open: bool = False,
    whatsapp_template_ready: bool = False,
    daily_voice_calls_used: int = 0,
) -> ContactSelectionResult:
    """Select an approved contact strictly inside `(department_id, jurisdiction_id)` scope.

    Never invents a contact. Independently evaluates Email, WhatsApp, and Voice readiness so
    WhatsApp-only NEVER requires Gmail or an email address.
    """
    scoped = [
        c
        for c in contacts
        if c.is_active
        and c.department_id == department_id
        and (c.jurisdiction_id is None or jurisdiction_id is None or c.jurisdiction_id == jurisdiction_id)
    ]
    if requested_contact_id:
        scoped = [c for c in scoped if c.contact_id == requested_contact_id]

    if not scoped:
        blocker = CommunicationBlocker(
            channel="directory",
            code="CONTACT_OUT_OF_SCOPE" if requested_contact_id else "NO_APPROVED_CONTACT",
            detail=(
                "Requested contact is inactive or outside this department/jurisdiction scope."
                if requested_contact_id
                else "No active approved contact exists for this department/jurisdiction."
            ),
            actionable_next_step="Add or activate an approved contact in the department directory before dispatching.",
        )
        return ContactSelectionResult(
            selected=None,
            available_channels=(),
            blocked_channels={},
            blockers=(blocker,),
        )

    # Prefer a contact matching requested channels and explicit preferred_channel deterministically.
    def _rank(c: ApprovedDirectoryContact) -> tuple[int, int, str]:
        pref_hit = 0 if c.preferred_channel in requested_channels else 1
        wa_ok = 0 if (c.whatsapp_phone_valid and c.whatsapp_opt_in_status in {"opted_in", "verified"}) else 1
        return (pref_hit, wa_ok, c.contact_id)

    chosen = sorted(scoped, key=_rank)[0]
    allowed_set = {x.strip().lower() for x in chosen.allowed_channels}
    available: list[ChannelKind] = []
    blocked_by_ch: dict[ChannelKind, tuple[CommunicationBlocker, ...]] = {}
    all_blockers: list[CommunicationBlocker] = []

    strict_lab = resolve_server_lab_mock_mode(settings)

    for ch in requested_channels:
        ch_blockers: list[CommunicationBlocker] = []
        if ch == "email":
            if not (chosen.email and "@" in chosen.email):
                ch_blockers.append(
                    CommunicationBlocker(
                        channel="email",
                        code="MISSING_EMAIL_ADDRESS",
                        detail="Selected contact has no valid email address.",
                        actionable_next_step="Use WhatsApp-only if consented, or add a verified email address.",
                    )
                )
            if not email_provider_ready:
                ch_blockers.append(
                    CommunicationBlocker(
                        channel="email",
                        code="EMAIL_NOT_CONFIGURED",
                        detail="Department Gmail mailbox / SMTP provider is unavailable.",
                        actionable_next_step="Connect department Gmail mailbox or choose WhatsApp-only.",
                    )
                )
            paused, pcode = is_channel_blocked(settings, "EMAIL")
            if paused:
                ch_blockers.append(
                    CommunicationBlocker(
                        channel="email",
                        code=pcode or "CHANNEL_PAUSED",
                        detail="Email channel is paused by Operations controls.",
                        actionable_next_step="Resume Email in Admin -> Operations.",
                    )
                )
        elif ch == "whatsapp":
            if ch not in allowed_set and chosen.preferred_channel not in {"whatsapp", "both"}:
                ch_blockers.append(
                    CommunicationBlocker(
                        channel="whatsapp",
                        code="CHANNEL_NOT_ALLOWED_FOR_CONTACT",
                        detail="Selected contact is not enabled for WhatsApp coordination.",
                        actionable_next_step="Select a WhatsApp-enabled contact or update directory preferences.",
                    )
                )
            e164, valid = normalize_e164_phone(chosen.whatsapp_phone)
            if not chosen.whatsapp_phone_valid or not e164 or not valid:
                ch_blockers.append(
                    CommunicationBlocker(
                        channel="whatsapp",
                        code="INVALID_PHONE",
                        detail="Selected contact has no valid E.164 WhatsApp number.",
                        actionable_next_step="Verify an E.164 WhatsApp number in the contact directory.",
                    )
                )
            if chosen.whatsapp_opt_in_status not in {"opted_in", "verified"}:
                ch_blockers.append(
                    CommunicationBlocker(
                        channel="whatsapp",
                        code="MISSING_WHATSAPP_CONSENT",
                        detail="Selected contact has not granted WhatsApp opt-in consent.",
                        actionable_next_step="Obtain and record explicit WhatsApp opt-in before dispatching.",
                    )
                )
            if not whatsapp_window_open and not whatsapp_template_ready:
                ch_blockers.append(
                    CommunicationBlocker(
                        channel="whatsapp",
                        code="WHATSAPP_WINDOW_CLOSED_NO_TEMPLATE",
                        detail="24h inbound service window is closed and no approved Meta template is configured.",
                        actionable_next_step="Wait for inbound contact reply or configure an approved Meta utility template.",
                    )
                )
            if not (settings.whatsapp_enabled and settings.whatsapp_send_enabled):
                ch_blockers.append(
                    CommunicationBlocker(
                        channel="whatsapp",
                        code="WHATSAPP_DISABLED",
                        detail="WhatsApp sending is disabled by configuration.",
                        actionable_next_step="Enable WHATSAPP_ENABLED and WHATSAPP_SEND_ENABLED only after approval.",
                    )
                )
            if strict_lab:
                ch_blockers.append(
                    CommunicationBlocker(
                        channel="whatsapp",
                        code="LAB_MOCK_ONLY_BLOCKED",
                        detail="Strict lab mode blocks live WhatsApp sends.",
                        actionable_next_step="Disable strict lab mode only for approved live testing.",
                    )
                )
            paused, pcode = is_channel_blocked(settings, "WHATSAPP")
            if paused:
                ch_blockers.append(
                    CommunicationBlocker(
                        channel="whatsapp",
                        code=pcode or "CHANNEL_PAUSED",
                        detail="WhatsApp channel is paused by Operations controls.",
                        actionable_next_step="Resume WhatsApp in Admin -> Operations.",
                    )
                )
        elif ch == "voice":
            v_gate = validate_voice_channel_gate(
                settings,
                transport="outbound_pstn_paid",
                voice_consent_confirmed=chosen.voice_consent_confirmed,
                identity_verified=True,
                case_owner_match=True,
                opted_out=chosen.whatsapp_opt_in_status == "opted_out",
                sensitive_or_identity_hiding=False,
                phone_e164=chosen.whatsapp_phone,
                daily_calls_used=daily_voice_calls_used,
            )
            ch_blockers.extend(v_gate.blockers)

        if ch_blockers:
            blocked_by_ch[ch] = tuple(ch_blockers)
            all_blockers.extend(ch_blockers)
        else:
            available.append(ch)

    return ContactSelectionResult(
        selected=chosen,
        available_channels=tuple(available),
        blocked_channels=blocked_by_ch,
        blockers=tuple(all_blockers),
    )


def build_employee_communication_proposal(
    settings: Settings,
    *,
    grievance_id: str,
    tracking_ref: str,
    case_version: int,
    current_case_version: int,
    workflow_epoch: int,
    current_workflow_epoch: int,
    policy_version: str,
    current_policy_version: str,
    work_order_task_id: str | None,
    work_order_revision: int | None,
    current_order_version: int | None,
    selection: ContactSelectionResult,
    requested_channels: tuple[ChannelKind, ...],
    subject: str,
    body_text: str,
    sensitive_or_identity_hiding: bool,
    voice_objective: VoiceObjectiveKind | None = None,
    voice_cycle_id: str | None = None,
) -> EmployeeCommunicationProposal:
    """Create one unified, pinned, auditable communication proposal initiated by the AI employee.

    Always requires explicit officer approval (`auto_execute=False`) and reuses
    `evaluate_pre_dispatch_fences` so stale versions/epochs/missing policy fail closed.
    """
    blockers: list[CommunicationBlocker] = list(selection.blockers)
    clean_policy = (policy_version or "").strip()
    if not clean_policy or clean_policy.lower() == "unresolved":
        blockers.append(
            CommunicationBlocker(
                channel="policy",
                code="MISSING_POLICY_VERSION",
                detail="An authoritative active policy version is required before proposing dispatch.",
                actionable_next_step="Resolve the active policy snapshot before retrying.",
            )
        )
    if "voice" in requested_channels:
        if not voice_objective:
            blockers.append(
                CommunicationBlocker(
                    channel="voice",
                    code="MISSING_VOICE_OBJECTIVE",
                    detail="Voice proposal requires a validated objective from case state.",
                    actionable_next_step="Specify clarification, resolution_verification, or contractor_followup.",
                )
            )
        elif voice_objective == "resolution_verification" and not voice_cycle_id:
            blockers.append(
                CommunicationBlocker(
                    channel="voice",
                    code="MISSING_VERIFICATION_CYCLE",
                    detail="Resolution verification calls must be bound to an active cycle_id.",
                    actionable_next_step="Open a verification cycle before proposing a verification call.",
                )
            )

    chosen = selection.selected
    if chosen is not None and clean_policy and clean_policy.lower() != "unresolved":
        # Verify canonical pre-dispatch fences for each requested non-blocked channel.
        for ch in requested_channels:
            if ch in selection.blocked_channels:
                continue
            try:
                gid_uuid = uuid.UUID(grievance_id)
            except ValueError:
                gid_uuid = uuid.uuid5(uuid.NAMESPACE_URL, f"grievance:{grievance_id}")
            cmd = CommunicationCommand(
                command_id=f"emp-prop:{grievance_id}:{ch}:v{case_version}:e{workflow_epoch}",
                case_ref=tracking_ref,
                grievance_id=gid_uuid,
                origin_kind="contractor_assignment",
                channel=ch,
                purpose="work_order_dispatch" if ch != "voice" else "followup",
                recipient_scope="contractor",
                recipient_ref=chosen.contact_id,
                case_version=case_version,
                workflow_epoch=workflow_epoch,
                policy_version=clean_policy,
                order_version=work_order_revision,
                consent_confirmed=(
                    True
                    if ch == "email"
                    else (
                        chosen.whatsapp_opt_in_status in {"opted_in", "verified"}
                        if ch == "whatsapp"
                        else chosen.voice_consent_confirmed
                    )
                ),
                requires_officer_approval=True,
                approved_by_user_id=None,  # Proposal is NEVER pre-approved!
            )
            fence = evaluate_pre_dispatch_fences(
                cmd,
                current_case_version=current_case_version,
                current_workflow_epoch=current_workflow_epoch,
                current_policy_version=(current_policy_version or "").strip(),
                current_order_version=current_order_version,
                recipient_verified=(ch == "email" and bool(chosen.email))
                or (ch == "whatsapp" and chosen.whatsapp_phone_valid and chosen.whatsapp_opt_in_status in {"opted_in", "verified"})
                or (ch == "voice" and chosen.voice_consent_confirmed),
            )
            # OFFICER_APPROVAL_REQUIRED is expected at proposal stage — every other failure blocks!
            if not fence.allowed and fence.reason_code != "OFFICER_APPROVAL_REQUIRED":
                blockers.append(
                    CommunicationBlocker(
                        channel=ch,
                        code=fence.reason_code or "PRE_DISPATCH_FENCE_FAILED",
                        detail=fence.detail,
                        actionable_next_step="Refresh case state, version, epoch, or policy snapshot before re-proposing.",
                    )
                )

    digest = compute_communication_content_digest(
        grievance_id=grievance_id,
        tracking_ref=tracking_ref,
        case_version=case_version,
        workflow_epoch=workflow_epoch,
        policy_version=clean_policy,
        work_order_task_id=work_order_task_id,
        work_order_revision=work_order_revision,
        contact_id=chosen.contact_id if chosen else None,
        selected_channels=requested_channels,
        subject=subject,
        body_text=body_text,
        voice_objective=voice_objective,
        voice_cycle_id=voice_cycle_id,
    )
    return EmployeeCommunicationProposal(
        proposal_id=f"cprop_{uuid.uuid4().hex[:12]}",
        initiated_by="department_ai_employee",
        grievance_id=grievance_id,
        tracking_ref=tracking_ref,
        case_version=int(case_version),
        workflow_epoch=int(workflow_epoch),
        policy_version=clean_policy,
        work_order_task_id=work_order_task_id,
        work_order_revision=work_order_revision,
        contact_id=chosen.contact_id if chosen else None,
        contact_version=chosen.contact_version if chosen else None,
        selected_channels=requested_channels,
        subject=subject.strip()[:220],
        body_text=body_text.strip()[:4000],
        content_digest=digest,
        voice_objective=voice_objective,
        voice_cycle_id=voice_cycle_id,
        sensitive_or_identity_hiding=bool(sensitive_or_identity_hiding),
        requires_officer_approval=True,
        auto_execute=False,
        allowed_to_queue=(len(selection.available_channels) > 0 and not any(b.channel == "policy" for b in blockers) and not any(b.code in {"STALE_CASE_VERSION", "STALE_WORKFLOW_EPOCH", "STALE_ORDER_VERSION", "STALE_POLICY_VERSION"} for b in blockers)),
        blockers=tuple(blockers),
    )
