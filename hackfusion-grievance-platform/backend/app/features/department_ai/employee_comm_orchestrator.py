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
            from app.features.whatsapp.service import (
                is_recipient_allowlisted,
                is_whatsapp_allowlisted_override_active,
            )

            if strict_lab and not (
                is_whatsapp_allowlisted_override_active(settings)
                and bool(e164)
                and is_recipient_allowlisted(settings, e164)
            ):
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


def _compute_resume_event_id(approval_id: str, workflow_epoch: int) -> str:
    return f"comm-dispatch-resume:{approval_id}:e{workflow_epoch}"


def _default_load_live_fence_state(
    conn: Any,
    settings: Settings,
    *,
    grievance_id: str,
    department_id: str,
    contact_id: str,
    work_order_task_id: str | None,
    pinned_policy_version: str,
) -> dict[str, Any]:
    """Read fresh live case, thread epoch, work order, contact, policy & channel readiness."""
    from app.features.work_orders.policy_incident_adapter import (
        verify_policy_version_against_active_pointer,
    )

    g_row = conn.execute(
        """
        SELECT g.id::text, g.tracking_ref, g.department_id::text, g.jurisdiction_id::text,
               g.version, g.status, g.is_sensitive, g.identity_hiding, g.title
        FROM app.grievances g
        WHERE g.id = %s::uuid
        LIMIT 1
        """,
        (grievance_id,),
    ).fetchone()
    if g_row is None:
        return {"found": False, "error_code": "GRIEVANCE_NOT_FOUND"}

    t_row = conn.execute(
        """
        SELECT id::text, epoch, status, department_code, incident_id
        FROM app.v4_workflow_threads
        WHERE grievance_id = %s::uuid OR case_id = %s
        ORDER BY updated_at DESC
        LIMIT 1
        """,
        (grievance_id, grievance_id),
    ).fetchone()

    if work_order_task_id:
        wo_row = conn.execute(
            """
            SELECT id::text, task_id, task_revision, status, officer_reviewed
            FROM app.v4_work_order_tasks
            WHERE case_id = %s AND task_id = %s
            ORDER BY updated_at DESC
            LIMIT 1
            """,
            (grievance_id, work_order_task_id),
        ).fetchone()
    else:
        wo_row = conn.execute(
            """
            SELECT id::text, task_id, task_revision, status, officer_reviewed
            FROM app.v4_work_order_tasks
            WHERE case_id = %s
            ORDER BY updated_at DESC
            LIMIT 1
            """,
            (grievance_id,),
        ).fetchone()

    mb_row = conn.execute(
        """
        SELECT 1 FROM app.department_mailbox_connections
        WHERE department_id = %s::uuid AND status = 'connected'
        LIMIT 1
        """,
        (department_id,),
    ).fetchone()
    email_ready = mb_row is not None and (settings.email_delivery_mode or "disabled").strip().lower() in {
        "sandbox",
        "live",
    }

    contact: ApprovedDirectoryContact | None = None
    fc_row = None
    try:
        conn.execute("SAVEPOINT exec_comm_fc_sp;")
        fc_row = conn.execute(
            """
            SELECT id::text, document_version_id::text, full_name, department_id::text,
                   jurisdiction_id::text, is_active, email, email_valid,
                   whatsapp_phone, whatsapp_phone_valid, whatsapp_opt_in_status,
                   allowed_channels, preferred_channel, voice_opt_in_status
            FROM app.field_contacts
            WHERE (id::text = %s OR extra_attributes->>'contact_id' = %s)
              AND department_id = %s::uuid
            LIMIT 1
            """,
            (contact_id, contact_id, department_id),
        ).fetchone()
        conn.execute("RELEASE SAVEPOINT exec_comm_fc_sp;")
    except Exception:
        conn.execute("ROLLBACK TO SAVEPOINT exec_comm_fc_sp;")
        fc_row = conn.execute(
            """
            SELECT id::text, document_version_id::text, full_name, department_id::text,
                   jurisdiction_id::text, is_active, email, email_valid,
                   whatsapp_phone, whatsapp_phone_valid, whatsapp_opt_in_status,
                   allowed_channels, preferred_channel, 'unknown'::text
            FROM app.field_contacts
            WHERE (id::text = %s OR extra_attributes->>'contact_id' = %s)
              AND department_id = %s::uuid
            LIMIT 1
            """,
            (contact_id, contact_id, department_id),
        ).fetchone()

    wa_window_open = False
    if fc_row is not None:
        raw_ch = fc_row[11]
        ch_tuple = (
            tuple(str(x).strip().lower() for x in json.loads(raw_ch))
            if isinstance(raw_ch, str)
            else (tuple(str(x).strip().lower() for x in raw_ch) if isinstance(raw_ch, list) else ("email",))
        )
        contact = ApprovedDirectoryContact(
            contact_id=str(fc_row[0]),
            contact_version=str(fc_row[1] or "v1"),
            full_name=str(fc_row[2] or ""),
            department_id=str(fc_row[3]),
            jurisdiction_id=str(fc_row[4]) if fc_row[4] else None,
            is_active=bool(fc_row[5]),
            email=str(fc_row[6]) if (fc_row[6] and bool(fc_row[7])) else None,
            whatsapp_phone=str(fc_row[8]) if fc_row[8] else None,
            whatsapp_phone_valid=bool(fc_row[9]),
            whatsapp_opt_in_status=str(fc_row[10] or "unknown"),
            allowed_channels=ch_tuple,
            preferred_channel=str(fc_row[12] or "email"),
            voice_consent_confirmed=(str(fc_row[13] or "unknown").lower() == "opted_in"),
        )
        if contact.whatsapp_phone:
            from_addr = (
                (settings.meta_whatsapp_phone_number_id or "").strip()
                if (settings.whatsapp_provider or "").strip().lower() == "meta_cloud"
                else (settings.twilio_whatsapp_sender or "").strip()
            )
            sw_row = conn.execute(
                """
                SELECT expires_at, opt_out_status
                FROM app.whatsapp_service_windows
                WHERE recipient_address = %s
                  AND (%s = '' OR from_address = %s)
                ORDER BY expires_at DESC
                LIMIT 1
                """,
                (contact.whatsapp_phone, from_addr, from_addr),
            ).fetchone()
            wa_window_open = bool(
                sw_row is not None
                and str(sw_row[1] or "active") != "opted_out"
                and sw_row[0] is not None
                and sw_row[0] > datetime.now(UTC)
            )

    wa_template_ready = bool(
        (settings.meta_whatsapp_template_contractor_name or "").strip()
        if (settings.whatsapp_provider or "").strip().lower() == "meta_cloud"
        else (settings.twilio_whatsapp_template_contractor_sid or "").strip()
    )
    active_policy_ver, pol_err = verify_policy_version_against_active_pointer(
        conn, expected_policy_version=pinned_policy_version
    )
    return {
        "found": True,
        "grievance_id": str(g_row[0]),
        "tracking_ref": str(g_row[1]),
        "department_id": str(g_row[2]),
        "jurisdiction_id": str(g_row[3]) if g_row[3] else None,
        "case_version": int(g_row[4]),
        "status": str(g_row[5]),
        "is_sensitive": bool(g_row[6]),
        "identity_hiding": bool(g_row[7]),
        "title": str(g_row[8] or ""),
        "thread_id": str(t_row[0]) if t_row else None,
        "workflow_epoch": int(t_row[1]) if t_row else 1,
        "department_code": str(t_row[3]) if (t_row and len(t_row) > 3 and t_row[3]) else "UNASSIGNED",
        "incident_id": str(t_row[4]) if (t_row and len(t_row) > 4 and t_row[4]) else None,
        "work_order_pk": str(wo_row[0]) if wo_row else None,
        "work_order_task_id": str(wo_row[1]) if wo_row else None,
        "work_order_revision": int(wo_row[2]) if (wo_row and wo_row[2] is not None) else None,
        "officer_reviewed": bool(wo_row[4]) if wo_row else False,
        "contact": contact,
        "email_provider_ready": email_ready,
        "whatsapp_window_open": wa_window_open,
        "whatsapp_template_ready": wa_template_ready,
        "active_policy_version": active_policy_ver,
        "policy_error": pol_err,
        "daily_voice_calls_used": 0,
    }


def default_email_gateway(
    *,
    actor: Any,
    settings: Settings,
    approval: Any,
    contact: ApprovedDirectoryContact,
    live: dict[str, Any],
    subject: str,
    body_text: str,
    idempotency_key: str,
    email_service_factory: Any | None = None,
) -> dict[str, Any]:
    """Reuse existing DepartmentEmailService (Gmail coordination) without duplicate sends."""
    from fastapi import HTTPException

    from app.features.department_ai.email_service import build_department_email_service
    from app.features.department_ai.gmail_client import generate_rfc822_message_id

    if not contact.email or "@" not in contact.email:
        return {
            "status": "BLOCKED",
            "delivered": False,
            "error_code": "MISSING_CONTACT_EMAIL",
        }
    svc = email_service_factory(settings) if email_service_factory else build_department_email_service(settings)
    dept_id = uuid.UUID(str(live["department_id"]))
    g_id = uuid.UUID(str(live["grievance_id"]))
    mailbox = svc._repo.get_mailbox_for_department(actor.user_id, dept_id)
    if mailbox is None or getattr(mailbox, "status", None) != "connected":
        return {
            "status": "BLOCKED",
            "delivered": False,
            "error_code": "EMAIL_MAILBOX_NOT_CONNECTED",
            "detail": f"Department mailbox status: {getattr(mailbox, 'status', 'unconfigured')}.",
        }

    existing = None
    if hasattr(svc._repo, "get_outbound_by_approval"):
        existing = svc._repo.get_outbound_by_approval(actor.user_id, approval.id)
    if existing is None and hasattr(svc._repo, "get_outbound_by_idempotency_key"):
        existing = svc._repo.get_outbound_by_idempotency_key(actor.user_id, idempotency_key)

    if existing is None:
        draft = svc._repo.create_outbound_email_draft(
            actor.user_id,
            mailbox_connection_id=mailbox.id,
            department_id=dept_id,
            grievance_id=g_id,
            intake_item_id=None,
            recipient_email=contact.email.strip().lower(),
            subject=subject.strip(),
            body_text=body_text.strip(),
            in_reply_to=None,
            references_header=None,
            provider_thread_id=None,
            rfc822_message_id=generate_rfc822_message_id(),
            idempotency_key=idempotency_key,
            propose_for_approval=False,
            rationale=f"Approved PROPOSE_COMMUNICATION {approval.id}",
        )
    else:
        draft = existing

    try:
        out = svc.execute_approved_email_send(actor, draft.id)
    except HTTPException as exc:
        return {
            "status": "BLOCKED",
            "delivered": False,
            "outbound_id": str(draft.id),
            "error_code": f"EMAIL_BLOCKED_{exc.status_code}",
            "detail": str(exc.detail)[:240],
        }

    st = str(getattr(out, "send_status", "") or "").upper()
    if st in {"SENT", "RECONCILED_ALREADY_SENT"}:
        # Provider acceptance (Gmail send_message HTTP 200) is NOT proof of recipient delivery!
        return {
            "status": "SENT",
            "delivered": False,
            "provider_accepted": True,
            "delivery_state": "ACCEPTED_BY_PROVIDER_NOT_CONFIRMED_DELIVERED",
            "outbound_id": str(out.id),
            "provider_id": getattr(out, "provider_message_id", None),
        }
    if st == "UNCERTAIN":
        return {
            "status": "UNKNOWN",
            "delivered": False,
            "delivery_state": "UNKNOWN",
            "outbound_id": str(out.id),
            "error_code": getattr(out, "error_code", None) or "SEND_UNCERTAIN",
        }
    return {
        "status": "FAILED",
        "delivered": False,
        "delivery_state": "FAILED",
        "outbound_id": str(out.id),
        "error_code": getattr(out, "error_code", None) or "EMAIL_SEND_FAILED",
    }


def default_voice_gateway(
    *,
    actor: Any,
    settings: Settings,
    approval: Any,
    contact: ApprovedDirectoryContact,
    live: dict[str, Any],
    objective: str,
    cycle_id: str | None,
    idempotency_key: str,
    voice_store_factory: Any | None = None,
) -> dict[str, Any]:
    """Reuse existing VoiceBridgeStore authorization/planner/reservation (no direct dial)."""
    from app.features.voice_bridge.store import create_default_voice_store

    if not settings.voice_integration_enabled:
        return {
            "status": "BLOCKED",
            "delivered": False,
            "live_call_dispatched": False,
            "error_code": "VOICE_INTEGRATION_DISABLED",
        }
    if not contact.voice_consent_confirmed:
        return {
            "status": "BLOCKED",
            "delivered": False,
            "live_call_dispatched": False,
            "error_code": "MISSING_VOICE_CONSENT",
        }
    phone = (contact.whatsapp_phone or "").strip()
    if not phone:
        return {
            "status": "BLOCKED",
            "delivered": False,
            "live_call_dispatched": False,
            "error_code": "MISSING_AUTHORIZED_PHONE",
        }

    store = voice_store_factory(settings) if voice_store_factory else create_default_voice_store(settings)
    event_kind = (
        "resolution_verification"
        if str(objective or "").strip().lower() == "resolution_verification"
        else "missing_essential_info"
    )
    raw_case_status = str(live.get("status") or "active").strip().upper()
    planner_case_status = (
        "active"
        if raw_case_status not in {"CLOSED", "REJECTED", "WITHDRAWN", "DRAFT"}
        else raw_case_status.lower()
    )
    planned = store.enqueue_and_optionally_approve_intent(
        case_ref=str(live["tracking_ref"]),
        case_version=int(live["case_version"]),
        event_kind=event_kind,
        cycle_id=cycle_id,
        authorized_phone=phone,
        consent_active=True,
        opted_out=False,
        declined_before=False,
        already_answered=False,
        case_status=planner_case_status,
        deadline_epoch=None,
        high_risk_or_sensitive=bool(live.get("is_sensitive") or live.get("identity_hiding")),
        summary=f"Approved voice intent {approval.id} ({objective or event_kind})"[:240],
        approve=True,
    )
    intent_id = str((planned or {}).get("intent_id") or "") or None
    if not settings.voice_live_calls_enabled:
        return {
            "status": "BLOCKED",
            "delivered": False,
            "delivery_state": "INTENT_PLANNED_LIVE_DISABLED",
            "live_call_dispatched": False,
            "intent_id": intent_id,
            "error_code": "VOICE_LIVE_CALLS_DISABLED",
        }

    store.reserve_slot(
        reservation_id=idempotency_key,
        actor_key=f"comm:{actor.user_id}",
        case_ref=str(live["tracking_ref"]),
        transport="pstn_outbound",
        daily_cap=int(settings.voice_daily_call_cap),
        cooldown_seconds=int(settings.voice_cooldown_seconds),
    )
    planner_status = str((planned or {}).get("status") or "scheduled")
    return {
        "status": "QUEUED",
        "delivered": False,
        "provider_accepted": False,
        "delivery_state": "QUEUED_NOT_DELIVERED",
        "planner_status": planner_status,
        "live_call_dispatched": False,
        "intent_id": intent_id,
        "provider_id": idempotency_key,
    }


def _default_emit_v4_resume_event(
    conn: Any,
    *,
    actor: Any,
    approval_id: str,
    resume_event_id: str,
    live: dict[str, Any],
    succeeded_channels: list[str],
    confirmed_delivered_channels: list[str],
    provider_accepted_channels: list[str],
    queued_channels: list[str],
    delivery_state: str,
    partial_failure: bool,
    content_digest: str,
) -> dict[str, Any]:
    """Emit canonical V4 inbox event and wake at most ONE matching durable wait."""
    if live.get("work_order_pk"):
        conn.execute(
            """
            INSERT INTO app.v4_work_order_events (
                work_order_task_pk, event_kind, actor_id, note, event_payload
            )
            VALUES (%s::uuid, 'communication.dispatched', %s, %s, %s::jsonb)
            """,
            (
                str(live["work_order_pk"]),
                str(actor.user_id),
                (
                    f"Approved communication {delivery_state} on {','.join(succeeded_channels)} "
                    f"(confirmed_delivered={','.join(confirmed_delivered_channels) or 'none'}, "
                    f"provider_accepted={','.join(provider_accepted_channels) or 'none'}, "
                    f"queued={','.join(queued_channels) or 'none'}, partial={partial_failure})."
                ),
                json.dumps(
                    {
                        "approval_id": approval_id,
                        "resume_event_id": resume_event_id,
                        "delivery_state": delivery_state,
                        "succeeded_channels": succeeded_channels,
                        "delivered_channels": confirmed_delivered_channels,
                        "provider_accepted_channels": provider_accepted_channels,
                        "queued_channels": queued_channels,
                        "partial_failure": partial_failure,
                        "content_digest": content_digest,
                    }
                ),
            ),
        )

    thread_id = live.get("thread_id")
    epoch = int(live.get("workflow_epoch") or 1)
    if not thread_id:
        return {
            "resume_emitted": False,
            "resume_reason": "NO_WORKFLOW_THREAD",
            "woken_wait_id": None,
            "resume_job_id": None,
        }

    authority_version = int(live.get("authority_version") or 1)
    event_payload = {
        "approval_id": approval_id,
        "resume_event_id": resume_event_id,
        "delivery_state": delivery_state,
        "succeeded_channels": succeeded_channels,
        "delivered_channels": confirmed_delivered_channels,
        "provider_accepted_channels": provider_accepted_channels,
        "queued_channels": queued_channels,
        "partial_failure": partial_failure,
        "content_digest": content_digest,
        "authority_version": authority_version,
        "task_id": live.get("work_order_task_id"),
    }
    conn.execute(
        """
        INSERT INTO app.v4_event_inbox (
            event_id, idempotency_key, kind, case_id, epoch, revision,
            incident_id, task_id, cycle_id, correlation_id, policy_version,
            department_code, payload, occurred_at
        )
        VALUES (
            %s, %s, 'FIELD_PROOF_OR_DISPATCH_RESULT', %s, %s, %s,
            %s, %s, %s, %s, %s,
            %s, %s::jsonb, now()
        )
        ON CONFLICT (event_id) DO NOTHING
        """,
        (
            resume_event_id,
            f"comm-resume:{approval_id}:e{epoch}",
            str(live["grievance_id"]),
            epoch,
            int(live.get("case_version") or 1),
            live.get("incident_id"),
            live.get("work_order_task_id"),
            None,
            approval_id,
            str(live.get("active_policy_version") or "V4"),
            str(live.get("department_code") or "UNASSIGNED"),
            json.dumps(event_payload),
        ),
    )

    woken_row = conn.execute(
        """
        WITH target AS (
            SELECT id
            FROM app.v4_workflow_waits
            WHERE thread_id = %s::uuid
              AND status = 'WAITING'
              AND pinned_epoch = %s
              AND resume_event_kind = 'FIELD_PROOF_OR_DISPATCH_RESULT'
              AND (%s::text IS NULL OR task_id IS NULL OR task_id = %s::text)
            ORDER BY created_at ASC
            LIMIT 1
            FOR UPDATE
        )
        UPDATE app.v4_workflow_waits w
        SET status = 'WOKEN_BY_EVENT',
            woke_by_event_id = %s,
            woken_at = now()
        FROM target
        WHERE w.id = target.id
        RETURNING w.id::text, w.pinned_graph_revision, w.wake_at, w.task_id
        """,
        (
            str(thread_id),
            epoch,
            live.get("work_order_task_id"),
            live.get("work_order_task_id"),
            resume_event_id,
        ),
    ).fetchone()
    if woken_row is None:
        return {
            "resume_emitted": False,
            "resume_reason": "NO_MATCHING_WAITING_ROW",
            "woken_wait_id": None,
            "resume_job_id": None,
        }

    woken_wait_id = str(woken_row[0])
    graph_rev = str(woken_row[1] or "v4-a07-dispatch-prep-v1")
    preserved_wake_at = woken_row[2] if len(woken_row) > 2 else None
    bound_task_id = str(woken_row[3]) if (len(woken_row) > 3 and woken_row[3]) else live.get("work_order_task_id")

    # Dispatch resume job MUST execute immediately (wake_at = NULL); keep the durable
    # reply deadline on the canonical EVENT_OR_TIMER wait / checkpoint_payload instead!
    j_row = conn.execute(
        """
        INSERT INTO app.workflow_jobs (
            job_type, grievance_id, department_id, workflow_thread_id,
            workflow_epoch, pinned_graph_revision, checkpoint_cursor,
            idempotency_key, status, attempt_count, wake_at
        )
        VALUES (
            'v4_durable_workflow_step', %s::uuid, %s::uuid, %s::uuid,
            %s, %s, 'a07:COMMUNICATION_DISPATCH_RESULT',
            %s, 'PENDING', 0, NULL
        )
        ON CONFLICT (idempotency_key) DO NOTHING
        RETURNING id::text
        """,
        (
            str(live["grievance_id"]),
            str(live["department_id"]),
            str(thread_id),
            epoch,
            graph_rev,
            f"v4:comm-resume:{resume_event_id}",
        ),
    ).fetchone()
    resume_cp_patch = {
        "last_dispatch_resume_event_id": resume_event_id,
        "last_dispatch_approval_id": approval_id,
        "last_dispatch_task_id": bound_task_id,
        "last_dispatch_reply_due_at": (
            preserved_wake_at.isoformat()
            if hasattr(preserved_wake_at, "isoformat")
            else (str(preserved_wake_at) if preserved_wake_at else None)
        ),
        "last_dispatch_delivery_state": delivery_state,
        "last_dispatch_delivered_channels": confirmed_delivered_channels,
        "last_dispatch_provider_accepted_channels": provider_accepted_channels,
        "last_dispatch_queued_channels": queued_channels,
        "last_dispatch_case_version": int(live.get("case_version") or 1),
        "last_dispatch_authority_version": authority_version,
    }
    # Preserve unrelated active leases! Persist event correlation in checkpoint_payload
    # (real app.workflow_jobs has no JSON payload column) and transition READY.
    conn.execute(
        """
        UPDATE app.v4_workflow_threads
        SET status = 'READY',
            checkpoint_cursor = 'a07:COMMUNICATION_DISPATCH_RESULT',
            checkpoint_payload = COALESCE(checkpoint_payload, '{}'::jsonb) || %s::jsonb,
            revision = revision + 1,
            active_lease_owner = CASE
                WHEN lease_until IS NULL OR lease_until <= now() THEN NULL
                ELSE active_lease_owner
            END,
            lease_until = CASE
                WHEN lease_until IS NULL OR lease_until <= now() THEN NULL
                ELSE lease_until
            END,
            updated_at = now()
        WHERE id = %s::uuid
        """,
        (json.dumps(resume_cp_patch), str(thread_id)),
    )
    return {
        "resume_emitted": True,
        "resume_reason": "WOKEN_BY_EVENT",
        "woken_wait_id": woken_wait_id,
        "resume_job_id": str(j_row[0]) if j_row is not None else None,
        "preserved_reply_due_at": resume_cp_patch["last_dispatch_reply_due_at"],
    }


def _persist_approval_execution_result(
    conn: Any,
    *,
    approval_id: str,
    approval_status: str,
    execution_result: dict[str, Any],
    mark_executed_at: bool = False,
) -> None:
    if mark_executed_at:
        conn.execute(
            """
            UPDATE app.ai_action_approvals
            SET status = %s,
                executed_at = COALESCE(executed_at, now()),
                execution_result = %s::jsonb,
                updated_at = now()
            WHERE id = %s::uuid
            """,
            (approval_status, json.dumps(execution_result, default=str), approval_id),
        )
    else:
        conn.execute(
            """
            UPDATE app.ai_action_approvals
            SET status = %s,
                execution_result = %s::jsonb,
                updated_at = now()
            WHERE id = %s::uuid
            """,
            (approval_status, json.dumps(execution_result, default=str), approval_id),
        )


def execute_approved_communication_proposal(
    actor: Any,
    approval: Any,
    settings: Settings,
    *,
    tx_factory: Any | None = None,
    state_loader: Any | None = None,
    email_gateway: Any | None = None,
    whatsapp_gateway: Any | None = None,
    voice_gateway: Any | None = None,
    resume_emitter: Any | None = None,
) -> dict[str, Any]:
    """Canonical production executor for officer-approved `PROPOSE_COMMUNICATION` approvals."""
    from app.core.database import open_backend_service_transaction
    from app.features.whatsapp.service import is_recipient_allowlisted

    open_tx = tx_factory or (lambda: open_backend_service_transaction(settings))
    approval_id = str(approval.id)
    payload = dict(approval.action_payload or {})
    idempotency_key = f"comm-approval:{approval_id}"

    pinned_channels = tuple(
        str(c).strip().lower()
        for c in (payload.get("selected_channels") or [])
        if str(c).strip().lower() in {"email", "whatsapp", "voice"}
    )
    pinned_req_channels = tuple(
        str(c).strip().lower()
        for c in (payload.get("requested_channels") or pinned_channels)
        if str(c).strip().lower() in {"email", "whatsapp", "voice"}
    )
    recomputed_digest = compute_communication_content_digest(
        grievance_id=str(payload.get("grievance_id") or approval.grievance_id),
        tracking_ref=str(payload.get("tracking_ref") or ""),
        case_version=int(payload.get("case_version") or approval.expected_case_version),
        workflow_epoch=int(payload.get("workflow_epoch") or 1),
        policy_version=str(payload.get("policy_version") or ""),
        work_order_task_id=payload.get("work_order_task_id"),
        work_order_revision=payload.get("work_order_revision"),
        contact_id=payload.get("contact_id"),
        selected_channels=pinned_req_channels,
        subject=str(payload.get("subject") or ""),
        body_text=str(payload.get("body_text") or ""),
        voice_objective=payload.get("voice_objective"),
        voice_cycle_id=payload.get("voice_cycle_id"),
    )
    pinned_digest = str(payload.get("content_digest") or "")

    with open_tx() as conn:
        row = conn.execute(
            """
            SELECT status, execution_result
            FROM app.ai_action_approvals
            WHERE id = %s::uuid
            FOR UPDATE
            """,
            (approval_id,),
        ).fetchone()
        if row is None:
            return {"status": "BLOCKED", "reason_code": "APPROVAL_NOT_FOUND", "dispatched": False}
        cur_status = str(row[0] or "")
        cur_res = dict(row[1] or {}) if isinstance(row[1], dict) else {}
        claim_state = str(cur_res.get("claim_state") or "")
        if cur_status == "EXECUTED" or claim_state == "EXECUTED":
            return {**cur_res, "replayed": True}
        if claim_state == "CLAIMING":
            return {
                "status": "BLOCKED",
                "reason_code": "DISPATCH_ALREADY_IN_FLIGHT",
                "dispatched": False,
                "idempotency_key": idempotency_key,
            }
        if claim_state == "UNKNOWN":
            return {
                "status": "UNKNOWN",
                "reason_code": "PRIOR_DISPATCH_OUTCOME_UNKNOWN",
                "dispatched": False,
                "idempotency_key": idempotency_key,
            }
        if cur_status != "APPROVED":
            return {
                "status": "BLOCKED",
                "reason_code": f"APPROVAL_NOT_APPROVED_{cur_status}",
                "dispatched": False,
            }

        if not pinned_digest or recomputed_digest != pinned_digest:
            blocked_res = {
                "status": "BLOCKED",
                "claim_state": "FAILED",
                "reason_code": "CONTENT_DIGEST_MISMATCH",
                "detail": "Approved communication payload digest does not match pinned content_digest.",
                "dispatched": False,
                "resume_emitted": False,
                "idempotency_key": idempotency_key,
            }
            _persist_approval_execution_result(
                conn, approval_id=approval_id, approval_status="FAILED", execution_result=blocked_res
            )
            return blocked_res

        loader = state_loader or _default_load_live_fence_state
        live = loader(
            conn,
            settings,
            grievance_id=str(approval.grievance_id),
            department_id=str(approval.department_id),
            contact_id=str(payload.get("contact_id") or ""),
            work_order_task_id=payload.get("work_order_task_id"),
            pinned_policy_version=str(payload.get("policy_version") or ""),
        )
        fence_err: str | None = None
        if not live.get("found"):
            fence_err = str(live.get("error_code") or "GRIEVANCE_NOT_FOUND")
        elif int(live["case_version"]) != int(approval.expected_case_version):
            fence_err = "STALE_CASE_VERSION"
        elif int(live["workflow_epoch"]) != int(payload.get("workflow_epoch") or 1):
            fence_err = "STALE_WORKFLOW_EPOCH"
        elif (
            payload.get("work_order_revision") is not None
            and live.get("work_order_revision") is not None
            and int(live["work_order_revision"]) != int(payload["work_order_revision"])
        ):
            fence_err = "STALE_ORDER_VERSION"
        elif live.get("policy_error") or not live.get("active_policy_version"):
            fence_err = str(live.get("policy_error") or "STALE_POLICY_VERSION")
        elif live.get("contact") is None or not live["contact"].is_active:
            fence_err = "CONTACT_INACTIVE_OR_OUT_OF_SCOPE"

        if fence_err:
            blocked_res = {
                "status": "BLOCKED",
                "claim_state": "FAILED",
                "reason_code": fence_err,
                "detail": f"Live fence check failed before dispatch ({fence_err}).",
                "dispatched": False,
                "resume_emitted": False,
                "idempotency_key": idempotency_key,
            }
            _persist_approval_execution_result(
                conn, approval_id=approval_id, approval_status="FAILED", execution_result=blocked_res
            )
            return blocked_res

        contact: ApprovedDirectoryContact = live["contact"]
        if (
            payload.get("contact_version")
            and str(contact.contact_version) != str(payload.get("contact_version"))
        ):
            blocked_res = {
                "status": "BLOCKED",
                "claim_state": "FAILED",
                "reason_code": "STALE_CONTACT_VERSION",
                "detail": "Approved directory contact version changed before dispatch.",
                "dispatched": False,
                "resume_emitted": False,
                "idempotency_key": idempotency_key,
            }
            _persist_approval_execution_result(
                conn, approval_id=approval_id, approval_status="FAILED", execution_result=blocked_res
            )
            return blocked_res

        sel = select_approved_department_contact(
            settings,
            contacts=[contact],
            department_id=str(live["department_id"]),
            jurisdiction_id=live.get("jurisdiction_id"),
            requested_contact_id=contact.contact_id,
            requested_channels=pinned_channels,  # type: ignore[arg-type]
            email_provider_ready=bool(live.get("email_provider_ready", False)),
            whatsapp_window_open=bool(live.get("whatsapp_window_open", False)),
            whatsapp_template_ready=bool(live.get("whatsapp_template_ready", False)),
            daily_voice_calls_used=int(live.get("daily_voice_calls_used", 0)),
        )
        prior_receipts: dict[str, dict[str, Any]] = {
            str(r["channel"]): dict(r)
            for r in (cur_res.get("channel_receipts") or [])
            if isinstance(r, dict) and r.get("channel")
        }
        eligible_channels = [
            ch for ch in sel.available_channels
            if prior_receipts.get(ch, {}).get("status") not in {"SENT", "QUEUED"}
        ]
        blockers_list = [
            {"channel": b.channel, "code": b.code, "detail": b.detail}
            for b in sel.blockers
        ]
        if "whatsapp" in eligible_channels and not is_recipient_allowlisted(
            settings, str(contact.whatsapp_phone or "")
        ):
            eligible_channels.remove("whatsapp")
            blockers_list.append(
                {
                    "channel": "whatsapp",
                    "code": "RECIPIENT_NOT_ALLOWLISTED",
                    "detail": "Recipient phone is outside WHATSAPP_RECIPIENT_ALLOWLIST.",
                }
            )

        if not eligible_channels and not any(
            r.get("status") in {"SENT", "QUEUED"} for r in prior_receipts.values()
        ):
            blocked_res = {
                "status": "BLOCKED",
                "claim_state": "FAILED",
                "reason_code": blockers_list[0]["code"] if blockers_list else "NO_ELIGIBLE_CHANNEL",
                "detail": "All requested communication channels are disabled, unconfigured, or blocked.",
                "dispatched": False,
                "resume_emitted": False,
                "blockers": blockers_list,
                "channel_receipts": list(prior_receipts.values()),
                "idempotency_key": idempotency_key,
            }
            _persist_approval_execution_result(
                conn, approval_id=approval_id, approval_status="FAILED", execution_result=blocked_res
            )
            return blocked_res

        claim_token = str(uuid.uuid4())
        claiming_res = {
            "status": "CLAIMING",
            "claim_state": "CLAIMING",
            "claim_token": claim_token,
            "idempotency_key": idempotency_key,
            "content_digest": pinned_digest,
            "channel_receipts": list(prior_receipts.values()),
            "blockers": blockers_list,
        }
        _persist_approval_execution_result(
            conn, approval_id=approval_id, approval_status="APPROVED", execution_result=claiming_res
        )

    channel_receipts: dict[str, dict[str, Any]] = dict(prior_receipts)
    ambiguous_error = False
    for ch in eligible_channels:
        ch_idem = f"{idempotency_key}:{ch}"
        try:
            if ch == "email":
                if email_gateway is None:
                    channel_receipts[ch] = {
                        "channel": ch,
                        "status": "BLOCKED",
                        "error_code": "EMAIL_GATEWAY_NOT_WIRED",
                        "idempotency_key": ch_idem,
                    }
                    continue
                rcpt = email_gateway(
                    actor=actor,
                    settings=settings,
                    approval=approval,
                    contact=contact,
                    live=live,
                    subject=str(payload.get("subject") or ""),
                    body_text=str(payload.get("body_text") or ""),
                    idempotency_key=ch_idem,
                )
                channel_receipts[ch] = {"channel": ch, "idempotency_key": ch_idem, **dict(rcpt)}
            elif ch == "whatsapp":
                if whatsapp_gateway is not None:
                    rcpt = whatsapp_gateway(
                        actor=actor,
                        settings=settings,
                        approval=approval,
                        contact=contact,
                        live=live,
                        body_text=str(payload.get("body_text") or ""),
                        idempotency_key=ch_idem,
                    )
                    channel_receipts[ch] = {"channel": ch, "idempotency_key": ch_idem, **dict(rcpt)}
                else:
                    from app.features.whatsapp.repository import (
                        enqueue_contractor_whatsapp_if_enabled_in_tx,
                    )

                    with open_tx() as wconn:
                        wa_st, wa_val = enqueue_contractor_whatsapp_if_enabled_in_tx(
                            wconn,
                            settings,
                            grievance_id=str(live["grievance_id"]),
                            tracking_ref=str(live["tracking_ref"]),
                            department_id=str(live["department_id"]),
                            contact_id=contact.contact_id,
                            work_order_task_id=str(live.get("work_order_task_id") or approval_id),
                            workflow_epoch=int(live["workflow_epoch"]),
                            case_version=int(live["case_version"]),
                            summary=str(payload.get("subject") or live["title"]),
                            proof_required_label="Before/after proof required by policy.",
                            approved_body_override=str(payload.get("body_text") or ""),
                        )
                    channel_receipts[ch] = {
                        "channel": ch,
                        "status": "QUEUED" if wa_st in {"reserved", "duplicate"} else "BLOCKED",
                        "delivered": False,
                        "delivery_state": (
                            "QUEUED_NOT_DELIVERED" if wa_st in {"reserved", "duplicate"} else "BLOCKED"
                        ),
                        "provider_id": str(wa_val) if wa_st in {"reserved", "duplicate"} else None,
                        "error_code": None if wa_st in {"reserved", "duplicate"} else str(wa_val),
                        "idempotency_key": ch_idem,
                    }
            elif ch == "voice":
                if voice_gateway is None:
                    channel_receipts[ch] = {
                        "channel": ch,
                        "status": "BLOCKED",
                        "error_code": "VOICE_GATEWAY_NOT_ENABLED",
                        "idempotency_key": ch_idem,
                    }
                    continue
                rcpt = voice_gateway(
                    actor=actor,
                    settings=settings,
                    approval=approval,
                    contact=contact,
                    live=live,
                    objective=str(payload.get("voice_objective") or ""),
                    cycle_id=payload.get("voice_cycle_id"),
                    idempotency_key=ch_idem,
                )
                channel_receipts[ch] = {"channel": ch, "idempotency_key": ch_idem, **dict(rcpt)}
        except Exception as exc:
            ambiguous_error = True
            channel_receipts[ch] = {
                "channel": ch,
                "status": "UNKNOWN",
                "error_code": f"GATEWAY_EXCEPTION:{type(exc).__name__}",
                "idempotency_key": ch_idem,
            }

    confirmed_delivered_channels = [
        ch
        for ch, r in channel_receipts.items()
        if r.get("status") == "DELIVERED" or bool(r.get("delivered"))
    ]
    provider_accepted_channels = [
        ch
        for ch, r in channel_receipts.items()
        if r.get("status") == "SENT" and ch not in confirmed_delivered_channels
    ]
    queued_channels = [
        ch for ch, r in channel_receipts.items() if r.get("status") == "QUEUED"
    ]
    delivered_channels = [*confirmed_delivered_channels, *provider_accepted_channels]
    succeeded = [*delivered_channels, *queued_channels]
    failed_or_blocked = [ch for ch in pinned_channels if ch not in succeeded]
    partial_failure = bool(succeeded and (failed_or_blocked or blockers_list))
    resume_event_id = _compute_resume_event_id(approval_id, int(live["workflow_epoch"]))

    if ambiguous_error:
        final_approval_status = "FAILED"
        final_state = "UNKNOWN"
        delivery_state = "UNKNOWN"
    elif confirmed_delivered_channels and not provider_accepted_channels and not queued_channels and not failed_or_blocked:
        final_approval_status = "EXECUTED"
        final_state = "EXECUTED"
        delivery_state = "DELIVERED"
    elif provider_accepted_channels and not queued_channels and not failed_or_blocked:
        final_approval_status = "EXECUTED"
        final_state = "EXECUTED"
        delivery_state = "ACCEPTED_BY_PROVIDER_NOT_CONFIRMED_DELIVERED"
    elif queued_channels and not delivered_channels and not failed_or_blocked:
        final_approval_status = "EXECUTED"
        final_state = "QUEUED"
        delivery_state = "QUEUED_NOT_DELIVERED"
    elif succeeded:
        final_approval_status = "EXECUTED"
        final_state = "PARTIAL"
        delivery_state = (
            "PARTIAL_DELIVERY" if confirmed_delivered_channels
            else ("ACCEPTED_BY_PROVIDER_NOT_CONFIRMED_DELIVERED" if provider_accepted_channels else "QUEUED_NOT_DELIVERED")
        )
    else:
        final_approval_status = "FAILED"
        final_state = "BLOCKED"
        delivery_state = "BLOCKED"

    final_result: dict[str, Any] = {
        "status": final_state,
        "delivery_state": delivery_state,
        "delivered": bool(confirmed_delivered_channels and not failed_or_blocked),
        "claim_state": "UNKNOWN" if ambiguous_error else ("EXECUTED" if succeeded else "FAILED"),
        "claim_token": claim_token,
        "idempotency_key": idempotency_key,
        "content_digest": pinned_digest,
        "dispatched": bool(succeeded),
        "partial_failure": partial_failure,
        "succeeded_channels": succeeded,
        "delivered_channels": confirmed_delivered_channels,
        "provider_accepted_channels": provider_accepted_channels,
        "queued_channels": queued_channels,
        "failed_or_blocked_channels": failed_or_blocked,
        "channel_receipts": list(channel_receipts.values()),
        "blockers": blockers_list,
        "resume_event_id": resume_event_id if succeeded else None,
        "resume_emitted": False,
        "resume_reason": None,
        "woken_wait_id": None,
        "resume_job_id": None,
    }

    with open_tx() as conn:
        if succeeded and not cur_res.get("resume_emitted"):
            if resume_emitter is not None:
                resume_emitter(
                    conn,
                    approval_id=approval_id,
                    resume_event_id=resume_event_id,
                    live=live,
                    succeeded_channels=succeeded,
                    partial_failure=partial_failure,
                )
                final_result["resume_emitted"] = True
                final_result["resume_reason"] = "CUSTOM_EMITTER"
            else:
                wake_info = _default_emit_v4_resume_event(
                    conn,
                    actor=actor,
                    approval_id=approval_id,
                    resume_event_id=resume_event_id,
                    live=live,
                    succeeded_channels=succeeded,
                    confirmed_delivered_channels=confirmed_delivered_channels,
                    provider_accepted_channels=provider_accepted_channels,
                    queued_channels=queued_channels,
                    delivery_state=delivery_state,
                    partial_failure=partial_failure,
                    content_digest=pinned_digest,
                )
                final_result.update(wake_info)

        _persist_approval_execution_result(
            conn,
            approval_id=approval_id,
            approval_status=final_approval_status,
            execution_result=final_result,
            mark_executed_at=bool(succeeded),
        )

    return final_result
