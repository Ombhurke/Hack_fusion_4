"""Policy-authorized autonomous V4 grievance execution.

Core invariants:
- ONLY runs for non-critical, non-sensitive, non-identity-hiding grievances passing
  Category Master + local taluka rules (`require_review == False`) with an active
  verified policy snapshot, resolved jurisdiction, eligible officer, and verified
  in-scope Group 4 coordination contact (`eligible_coordination_contacts_in_tx`).
- Records genuine `actor_kind='system'` audit events (`AI_SYSTEM_POLICY`), NEVER
  fabricating officer approvals or marking `officer_reviewed=true`.
- Explicitly distinguishes **coordination contacts** (`INSPECTION_COORDINATION`,
  `contract_authority_verified=False`) from legal contract awards.
- Prefers WhatsApp when live token + consent + allowlist + window/template permit;
  otherwise Gmail OAuth. Voice is NEVER auto-dialed for routine dispatch.
- Reuses canonical `v4_work_order_tasks`, `field_work_tasks`, `department_email_outbound`,
  `field_work_communications`, `v4_dispatch_records`, and `v4_workflow_waits` — zero
  parallel work orders, zero duplicate emails, zero SLA resets!
- Auto-resolution requires verified evidence, applicable policy allowance, non-protected
  category, and explicit citizen confirmation — silence is NEVER confirmation.
"""

from __future__ import annotations

import hashlib
import json
from dataclasses import dataclass, field
from datetime import UTC, datetime, timedelta
from typing import Any, Literal
from uuid import UUID

from app.core.config import Settings
from app.core.database import open_backend_service_transaction
from app.features.department_ai.gmail_client import generate_rfc822_message_id
from app.features.v4_workspace.lifecycle_clocks_and_roster import (
    ProofGateInput,
    evaluate_proof_gate,
)
from app.features.whatsapp.service import is_recipient_allowlisted
from app.features.work_orders.policy_incident_adapter import load_active_policy_pointer_safely


@dataclass(frozen=True)
class AutonomousEligibilityResult:
    eligible: bool
    blockers: list[str] = field(default_factory=list)
    authority_kind: Literal["INSPECTION_COORDINATION", "CONTRACT_AUTHORITY", "NONE"] = "NONE"
    contract_authority_verified: bool = False
    policy_version: str | None = None
    auto_resolution_allowed: bool = False
    evidence_mode: str = "photo_required"


@dataclass(frozen=True)
class AutonomousChannelChoice:
    channel: Literal["whatsapp", "email", "none"]
    send_mode: Literal["TWILIO_WHATSAPP", "GMAIL_OAUTH", "SANDBOX", "MANUAL_COPY"]
    reason: str
    fallback_skipped: dict[str, str] = field(default_factory=dict)


@dataclass(frozen=True)
class AutonomousExecutionResult:
    executed: bool
    officer_assigned: bool
    assigned_officer_id: str | None
    selected_contact_id: str | None
    contact_version: str | None
    authority_kind: str
    contract_authority_verified: bool
    channel: str
    send_status: str
    outbound_email_id: str | None = None
    dispatch_id: str | None = None
    provider_message_id: str | None = None
    provider_thread_id: str | None = None
    field_work_task_id: str | None = None
    work_order_task_id: str | None = None
    new_case_version: int | None = None
    blockers: list[str] = field(default_factory=list)
    thread_cursor: str = "a06:AWAITING_OFFICER_APPROVAL"
    wait_event_kind: str = "OFFICER_WORK_ORDER_APPROVAL"
    sla_preserved: bool = True
    wake_at: datetime | None = None
    policy_version: str | None = None


def evaluate_autonomous_execution_eligibility(
    *,
    priority: str | None,
    category_priority: str | None = None,
    is_sensitive: bool,
    category_sensitive: bool = False,
    identity_hiding: bool,
    category_identity_hiding: bool = False,
    local_require_review: bool = False,
    active_policy_version: str | None,
    jurisdiction_id: str | None,
    eligible_officer_id: str | None,
    has_verified_coordination_contact: bool,
    has_verified_contract_authority: bool = False,
    auto_resolution_allowed: bool = False,
    evidence_mode: str = "photo_required",
) -> AutonomousEligibilityResult:
    """Deterministic policy gate deciding whether routine autonomous execution is allowed."""
    blockers: list[str] = []
    eff_prio = (priority or "").strip().upper()
    cat_prio = (category_priority or "").strip().upper()

    if eff_prio == "CRITICAL" or cat_prio == "CRITICAL":
        blockers.append("CRITICAL_PRIORITY_REQUIRES_HUMAN_REVIEW")
    if is_sensitive or category_sensitive:
        blockers.append("SENSITIVE_CASE_REQUIRES_HUMAN_REVIEW")
    if identity_hiding or category_identity_hiding:
        blockers.append("IDENTITY_HIDING_REQUIRES_HUMAN_REVIEW")
    if not auto_resolution_allowed:
        blockers.append("AUTO_RESOLUTION_DISABLED_BY_POLICY")
    if local_require_review:
        blockers.append("LOCAL_TALUKA_RULE_REQUIRES_REVIEW")
    if not (active_policy_version or "").strip():
        blockers.append("ACTIVE_POLICY_VERSION_UNRESOLVED")
    if not (jurisdiction_id or "").strip():
        blockers.append("JURISDICTION_UNRESOLVED")
    if not (eligible_officer_id or "").strip():
        blockers.append("NO_ELIGIBLE_OFFICER_AVAILABLE")
    if not has_verified_coordination_contact and not has_verified_contract_authority:
        blockers.append("NO_VERIFIED_SCOPED_CONTACT")

    authority_kind: Literal["INSPECTION_COORDINATION", "CONTRACT_AUTHORITY", "NONE"] = (
        "CONTRACT_AUTHORITY"
        if has_verified_contract_authority
        else ("INSPECTION_COORDINATION" if has_verified_coordination_contact else "NONE")
    )
    return AutonomousEligibilityResult(
        eligible=len(blockers) == 0,
        blockers=blockers,
        authority_kind=authority_kind,
        contract_authority_verified=bool(has_verified_contract_authority),
        policy_version=(active_policy_version or "").strip() or None,
        auto_resolution_allowed=bool(auto_resolution_allowed),
        evidence_mode=evidence_mode or "photo_required",
    )


def select_autonomous_dispatch_channel(
    settings: Settings,
    *,
    allowed_channels: tuple[str, ...] | list[str],
    email: str | None,
    email_valid: bool,
    mailbox_connected: bool,
    whatsapp_phone: str | None,
    whatsapp_phone_valid: bool,
    whatsapp_opt_in_status: str | None,
    whatsapp_window_open: bool = False,
    whatsapp_template_ready: bool = False,
) -> AutonomousChannelChoice:
    """Prefer authorized WhatsApp; fall back cleanly to Gmail. Never auto-dial voice."""
    ch_set = {str(c).strip().lower() for c in (allowed_channels or ())}
    skipped: dict[str, str] = {}

    # 1. Check WhatsApp eligibility strictly (no bypass!)
    wa_provider = str(getattr(settings, "whatsapp_provider", "meta_cloud") or "").strip().lower()
    wa_token_ok = bool(
        (getattr(settings, "meta_whatsapp_access_token", None) or "").strip()
        if wa_provider == "meta_cloud"
        else (getattr(settings, "twilio_auth_token", None) or "").strip()
    )
    if not (getattr(settings, "whatsapp_enabled", False) and getattr(settings, "whatsapp_send_enabled", False)):
        skipped["whatsapp"] = "WHATSAPP_SEND_DISABLED"
    elif not wa_token_ok:
        skipped["whatsapp"] = "WHATSAPP_CREDENTIALS_MISSING"
    elif "whatsapp" not in ch_set:
        skipped["whatsapp"] = "CHANNEL_NOT_ALLOWED_FOR_CONTACT"
    elif not (whatsapp_phone and whatsapp_phone_valid):
        skipped["whatsapp"] = "WHATSAPP_PHONE_INVALID"
    elif str(whatsapp_opt_in_status or "").lower() != "opted_in":
        skipped["whatsapp"] = "WHATSAPP_OPT_IN_MISSING"
    elif not (whatsapp_window_open or whatsapp_template_ready):
        skipped["whatsapp"] = "WHATSAPP_WINDOW_CLOSED_NO_TEMPLATE"
    elif not is_recipient_allowlisted(settings, whatsapp_phone):
        skipped["whatsapp"] = "WHATSAPP_RECIPIENT_NOT_ALLOWLISTED"
    else:
        return AutonomousChannelChoice(
            channel="whatsapp",
            send_mode="TWILIO_WHATSAPP",
            reason="WhatsApp authorized with active consent, credentials, and window/template.",
            fallback_skipped=skipped,
        )

    # 2. Fall back cleanly to Gmail OAuth (do not fail workflow because WhatsApp is off!)
    delivery_mode = str(getattr(settings, "email_delivery_mode", "disabled") or "disabled").strip().lower()
    if delivery_mode not in {"live", "sandbox"}:
        skipped["email"] = "EMAIL_DELIVERY_DISABLED"
    elif not mailbox_connected:
        skipped["email"] = "MAILBOX_NOT_CONNECTED"
    elif "email" not in ch_set:
        skipped["email"] = "CHANNEL_NOT_ALLOWED_FOR_CONTACT"
    elif not (email and email_valid and "@" in email):
        skipped["email"] = "EMAIL_INVALID_OR_MISSING"
    else:
        if delivery_mode == "sandbox":
            allow = {
                x.strip().lower()
                for x in str(getattr(settings, "email_sandbox_allowlist", "") or "").split(",")
                if x.strip()
            }
            if email.strip().lower() not in allow:
                skipped["email"] = "EMAIL_NOT_IN_SANDBOX_ALLOWLIST"
            else:
                return AutonomousChannelChoice(
                    channel="email",
                    send_mode="SANDBOX",
                    reason="WhatsApp unavailable; using authorized Gmail sandbox mailbox.",
                    fallback_skipped=skipped,
                )
        else:
            return AutonomousChannelChoice(
                channel="email",
                send_mode="GMAIL_OAUTH",
                reason="WhatsApp unavailable; falling back to connected department Gmail mailbox.",
                fallback_skipped=skipped,
            )

    return AutonomousChannelChoice(
        channel="none",
        send_mode="MANUAL_COPY",
        reason="No authorized live dispatch channel currently available.",
        fallback_skipped=skipped,
    )


def build_autonomous_inspection_email(
    *,
    tracking_ref: str,
    department_code: str,
    department_name: str,
    category_id: str,
    title: str,
    locality: str,
    sla_due_at: datetime | None,
    evidence_guidance: str,
    policy_version: str,
    contract_authority_verified: bool,
    site_pin: str | None = None,
    worker: str = "Field team",
    work_order_id: str | None = None,
    priority: str | None = None,
) -> tuple[str, str]:
    """Build honest, case-grounded inspection coordination email (never claims contract award)."""
    from app.features.ai_case.guardrails import redact_secrets
    from app.features.whatsapp.templates import format_sla_deadline_ist

    title = " ".join(redact_secrets(title).split())[:240]
    worker = " ".join(worker.split())[:80] or "Field team"
    area = " ".join(redact_secrets(locality).split())[:160] or "Check with the department"
    subject = f"[{tracking_ref}] Site inspection | {title[:90]}"
    lines = [
        f"Hello {worker},", "",
        f"Please inspect the reported issue for {department_name} ({department_code}).",
        "", "FIELD INSPECTION", title,
        f"Case  {tracking_ref}   |   Category  {category_id}",
    ]
    if work_order_id:
        lines.append(f"Work order  {work_order_id}")
    if priority:
        lines.append(f"Priority  {priority}")
    lines.extend([
        f"Service deadline  {format_sla_deadline_ist(sla_due_at)}",
        "", "SERVICE LOCATION", area,
        site_pin or "No confirmed pin available. Confirm the site with the department before travel.",
        "", "PLEASE REPLY IN THIS THREAD",
        "1. Confirm receipt and give your expected arrival time.",
        "2. Inspect the site and report your findings and any work completed.",
        f"3. Include the required evidence. {evidence_guidance}",
        "", "If you cannot attend, reply with the reason so we can reassign the visit.",
        "", f"LokSuno • {department_name} • AI_SYSTEM ({policy_version})",
    ])
    if not contract_authority_verified:
        lines.append("This inspection request is NOT a legal contract award or payment authorization.")
    body = "\n".join(lines)
    return subject[:220], body[:6000]


def evaluate_autonomous_closure_decision(
    *,
    priority: str | None,
    is_sensitive: bool,
    identity_hiding: bool,
    local_require_review: bool = False,
    policy_auto_resolution_allowed: bool,
    evidence_mode: str = "photo_required",
    transport_accepted: bool,
    claimed_completion: bool,
    file_valid: bool,
    officer_note_verified: bool = False,
    evidence_relevant: bool,
    evidence_adequate: bool,
    independently_verified: bool,
    evidence_is_stale_or_edited: bool,
    citizen_recommendation: str,
) -> tuple[bool, str]:
    """Strict closure gate: silence is NEVER confirmation, claims NEVER close cases."""
    if (priority or "").strip().upper() == "CRITICAL":
        return False, "CRITICAL_PRIORITY_MANDATORY_HUMAN_REVIEW"
    if local_require_review:
        return False, "LOCAL_RULE_REQUIRES_OFFICER_REVIEW"
    is_physical = str(evidence_mode or "").strip().lower() not in {"officer_note", "digital_receipt", "none"}
    # For officer_note categories (e.g. C004 low water pressure), verified note counts as valid artifact
    # ONLY when accompanied by independent verification + relevant/adequate evidence + citizen confirmation!
    effective_file_valid = bool(file_valid) or (
        str(evidence_mode or "").strip().lower() == "officer_note" and bool(officer_note_verified)
    )
    res = evaluate_proof_gate(
        ProofGateInput(
            transport_accepted=transport_accepted,
            claimed_completion=claimed_completion,
            file_valid=effective_file_valid,
            evidence_relevant=evidence_relevant,
            evidence_adequate=evidence_adequate,
            independently_verified=independently_verified,
            evidence_is_stale_or_edited=evidence_is_stale_or_edited,
            is_sensitive_or_identity_hiding=(is_sensitive or identity_hiding),
            is_physical_repair=is_physical,
            policy_auto_resolution_allowed=policy_auto_resolution_allowed,
            citizen_recommendation=citizen_recommendation,
        )
    )
    return res.can_auto_close_routine_digital, res.reason_code


def _policy_requires_review(conn: Any, gid: str, version: str | None) -> bool:
    """Re-read the effective master and taluka policy inside the case lock."""
    row = conn.execute(
        """
        SELECT g.requires_human_review OR NOT g.auto_resolution_allowed
            OR COALESCE(lr.require_review, false)
            OR g.department_id IS DISTINCT FROM COALESCE(lr.department_id, cm.responsible_department_id)
        FROM app.grievances g
        JOIN app.category_master cm ON cm.category_id = g.category_id
        LEFT JOIN app.jurisdictions j ON j.id = g.jurisdiction_id
        LEFT JOIN app.policy_local_rules lr ON lr.category_id = cm.category_id
            AND lr.policy_version = cm.policy_version
            AND (lr.jurisdiction_id = g.jurisdiction_id
                 OR lower(lr.taluka_name) = lower(j.name))
        WHERE g.id = %s::uuid AND cm.policy_version = %s
        ORDER BY 1 DESC NULLS FIRST
        LIMIT 1
        """,
        (gid, version),
    ).fetchone()
    return row is None or row[0] is not False


def execute_policy_authorized_autonomous_flow(
    settings: Settings,
    *,
    grievance_id: str,
    expected_case_version: int | None = None,
    expected_epoch: int | None = None,
    expected_task_id: str | None = None,
    approved_revision: int | None = None,
    preferred_contact_id: str | None = None,
    email_service: Any | None = None,
    tx_factory: Any | None = None,
) -> AutonomousExecutionResult:
    """Run policy-authorized autonomous officer assign -> work order -> dispatch -> wait.

    Idempotent & version-fenced:
    - Never creates duplicate `field_work_tasks`, `department_email_outbound`, or `v4_dispatch_records`.
    - Never resets `grievances.sla_due_at`.
    - Never fabricates officer approvals (`actor_kind='system'`, `officer_reviewed=False`).
    - Re-checks category, dept, jurisdiction, availability, capacity, contact version,
      active policy, case version, and epoch immediately before dispatch.
    """
    from app.features.department_ai.email_service import build_department_email_service
    from app.features.v4_workspace.reply_lifecycle import resolve_case_evidence_policy
    from app.features.work_orders.service import eligible_coordination_contacts_in_tx

    open_tx = tx_factory or (lambda: open_backend_service_transaction(settings))
    now = datetime.now(UTC)
    ack_due_at = now + timedelta(hours=4)
    commitment_due_at = now + timedelta(hours=24)

    prepared: dict[str, Any] | None = None
    with open_tx() as conn:
        g_row = conn.execute(
            """
            SELECT g.id::text, g.tracking_ref, g.version, g.status, g.priority,
                   g.is_sensitive, g.identity_hiding, g.category_id, ''::text AS subcategory,
                   g.department_id::text, d.source_department_id, d.department_name,
                   g.jurisdiction_id::text, j.jurisdiction_code, j.name,
                   g.assigned_officer_id::text, g.sla_due_at, g.broad_locality, g.title
            FROM app.grievances g
            JOIN app.departments d ON d.id = g.department_id
            LEFT JOIN app.jurisdictions j ON j.id = g.jurisdiction_id
            WHERE g.id::text = %s OR g.tracking_ref = %s
            LIMIT 1
            FOR UPDATE OF g
            """,
            (grievance_id, grievance_id),
        ).fetchone()
        if g_row is None:
            return AutonomousExecutionResult(
                executed=False, officer_assigned=False, assigned_officer_id=None,
                selected_contact_id=None, contact_version=None, authority_kind="NONE",
                contract_authority_verified=False, channel="none", send_status="NOT_FOUND",
                blockers=["CASE_NOT_FOUND"],
            )

        (
            gid, tracking_ref, case_ver, g_status, g_prio,
            is_sens, id_hide, cat_id, subcat,
            dept_uuid, dept_code, dept_name,
            jur_uuid, jur_code, jur_name,
            assigned_officer_id, sla_due_at, locality, title,
        ) = g_row
        case_ver = int(case_ver or 1)
        if expected_case_version is not None and case_ver != int(expected_case_version):
            return AutonomousExecutionResult(
                executed=False, officer_assigned=False, assigned_officer_id=assigned_officer_id,
                selected_contact_id=None, contact_version=None, authority_kind="NONE",
                contract_authority_verified=False, channel="none", send_status="STALE_VERSION",
                blockers=[f"STALE_CASE_VERSION:expected={expected_case_version},live={case_ver}"],
                new_case_version=case_ver,
            )

        cm_row = conn.execute(
            """
            SELECT sensitive, identity_hiding, default_priority, auto_resolution_allowed,
                   evidence_mode, policy_note, subcategory
            FROM app.category_master
            WHERE category_id = %s
            LIMIT 1
            """,
            (str(cat_id),),
        ).fetchone()
        cm_sens = bool(cm_row[0]) if cm_row else True
        cm_id_hide = bool(cm_row[1]) if cm_row else True
        cm_prio = str(cm_row[2] or "MEDIUM") if cm_row else "CRITICAL"
        cm_auto_res = bool(cm_row[3]) if cm_row else False
        cm_ev_mode = str(cm_row[4] or "photo_required") if cm_row else "photo_required"
        cm_policy_note = str(cm_row[5] or "") if cm_row else ""
        subcat = str(cm_row[6] or "") if (cm_row and len(cm_row) > 6) else ""

        ptr, _ = load_active_policy_pointer_safely(conn)
        policy_ver = str(ptr.version_tag) if ptr is not None else None

        local_rev = _policy_requires_review(conn, gid, policy_ver)
        # Thread lock + epoch fence
        t_row = conn.execute(
            """
            SELECT id::text, epoch, status, checkpoint_cursor, checkpoint_payload
            FROM app.v4_workflow_threads
            WHERE grievance_id = %s::uuid OR case_id = %s
            ORDER BY updated_at DESC
            LIMIT 1
            FOR UPDATE
            """,
            (gid, gid),
        ).fetchone()
        thread_id = str(t_row[0]) if t_row else None
        epoch = int(t_row[1]) if t_row else 1
        if expected_epoch is not None and epoch != int(expected_epoch):
            return AutonomousExecutionResult(
                executed=False, officer_assigned=False, assigned_officer_id=assigned_officer_id,
                selected_contact_id=None, contact_version=None, authority_kind="NONE",
                contract_authority_verified=False, channel="none", send_status="STALE_EPOCH",
                blockers=[f"STALE_EPOCH:expected={expected_epoch},live={epoch}"],
                new_case_version=case_ver,
            )

        # Eligible active/unexpired/available officer (strict jurisdiction scope!)
        selected_officer = str(assigned_officer_id) if assigned_officer_id else None
        if thread_id and g_status in {"TRIAGE_PENDING", "ASSIGNED", "IN_PROGRESS", "SUBMITTED"} and t_row[2] not in {"CANCELLED", "COMPLETED", "DEAD_LETTER"}:
            off_row = conn.execute(
                """
                SELECT sa.user_id::text,
                       (SELECT count(*)::int FROM app.grievances og
                        WHERE og.assigned_officer_id = sa.user_id
                          AND og.department_id = %s::uuid
                          AND og.status NOT IN ('RESOLVED','CLOSED','REJECTED','WITHDRAWN')) AS wl
                FROM app.staff_assignments sa
                WHERE sa.department_id = %s::uuid
                  AND sa.is_active = true
                  AND sa.role = 'officer'
                  AND (%s::uuid IS NULL OR sa.user_id = %s::uuid)
                  AND (sa.expires_at IS NULL OR sa.expires_at > now())
                  AND COALESCE(sa.availability_status, 'AVAILABLE') = 'AVAILABLE'
                  AND (
                      (%s::uuid IS NULL AND sa.jurisdiction_id IS NULL)
                      OR (%s::uuid IS NOT NULL AND (sa.jurisdiction_id = %s::uuid OR sa.jurisdiction_id IS NULL))
                  )
                ORDER BY wl ASC, sa.user_id ASC
                LIMIT 1
                """,
                (dept_uuid, dept_uuid, selected_officer, selected_officer, jur_uuid, jur_uuid, jur_uuid),
            ).fetchone()
            selected_officer = str(off_row[0]) if off_row else None
        else:
            selected_officer = None

        # Check Group 4 verified coordination contacts & separate contract authority!
        coord_contacts = eligible_coordination_contacts_in_tx(
            conn,
            department_id=str(dept_uuid),
            jurisdiction_id=str(jur_uuid) if jur_uuid else None,
            category_id=str(cat_id),
        )
        # A registry entry for another provider cannot authorize this contact.
        elig = evaluate_autonomous_execution_eligibility(
            priority=str(g_prio),
            category_priority=cm_prio,
            is_sensitive=bool(is_sens),
            category_sensitive=cm_sens,
            identity_hiding=bool(id_hide),
            category_identity_hiding=cm_id_hide,
            local_require_review=local_rev,
            active_policy_version=policy_ver,
            jurisdiction_id=str(jur_uuid) if jur_uuid else None,
            eligible_officer_id=selected_officer,
            has_verified_coordination_contact=bool(coord_contacts),
            has_verified_contract_authority=False,
            auto_resolution_allowed=cm_auto_res,
            evidence_mode=cm_ev_mode,
        )
        if not elig.eligible:
            return AutonomousExecutionResult(
                executed=False, officer_assigned=False, assigned_officer_id=assigned_officer_id,
                selected_contact_id=None, contact_version=None, authority_kind=elig.authority_kind,
                contract_authority_verified=elig.contract_authority_verified,
                channel="none", send_status="HUMAN_REVIEW_REQUIRED",
                blockers=elig.blockers, new_case_version=case_ver,
            )

        from app.features.whatsapp.repository import _active_from_address
        from app.features.whatsapp.schemas import normalize_e164

        mb_row = conn.execute(
            """
            SELECT id::text FROM app.department_mailbox_connections
            WHERE department_id = %s::uuid AND status = 'connected' AND email_address IS NOT NULL
            ORDER BY updated_at DESC LIMIT 1
            """,
            (dept_uuid,),
        ).fetchone()
        mb_id = str(mb_row[0]) if mb_row else None
        template = (settings.meta_whatsapp_template_contractor_name
                    if settings.whatsapp_provider == "meta_cloud"
                    else settings.twilio_whatsapp_template_contractor_sid)
        from .field_dispatch import active_inspections, at_capacity, rank_workers, service_pin

        pin = service_pin(conn, gid)
        inspections = active_inspections(conn, [c.id for c in coord_contacts], gid)
        candidates = rank_workers(coord_contacts, pin, inspections)
        blocked = set()
        for candidate in candidates:
            if preferred_contact_id and str(candidate.id) != preferred_contact_id:
                continue
            fc_row = conn.execute(
                """
                SELECT id::text, document_version_id::text, sheet_name, row_number,
                       full_name, email, email_valid, whatsapp_phone, whatsapp_phone_valid,
                       whatsapp_opt_in_status, allowed_channels, preferred_channel
                FROM app.field_contacts
                WHERE id = %s::uuid AND is_active AND department_id = %s::uuid
                  AND jurisdiction_id = %s::uuid AND verification_status = 'VERIFIED'
                  AND availability_status = 'AVAILABLE' AND %s = ANY(service_categories)
                FOR UPDATE
                """,
                (str(candidate.id), dept_uuid, jur_uuid, cat_id),
            ).fetchone()
            if not fc_row:
                continue
            # Recheck reservations after locking this contact. A competing case
            # may have filled the last slot while we were selecting a worker.
            latest_load = active_inspections(conn, [candidate.id], gid).get(candidate.id, 0)
            if at_capacity(candidate, latest_load):
                blocked.add("CONTACT_AT_CAPACITY")
                continue
            (fc_id, fc_doc_ver, fc_sheet, fc_row_num, fc_name, fc_email, fc_email_valid,
             fc_wa_phone, fc_wa_valid, fc_wa_opt_in, allowed, preferred) = fc_row
            phone = normalize_e164(fc_wa_phone or "")
            window = None
            if phone and preferred in ("whatsapp", "both"):
                window = conn.execute(
                    """
                    SELECT expires_at > now(), opt_out_status FROM app.whatsapp_service_windows
                    WHERE from_address = %s AND recipient_address = %s
                    """,
                    (_active_from_address(settings), phone),
                ).fetchone()
            ch_choice = select_autonomous_dispatch_channel(
                settings, allowed_channels=allowed or [],
                email=fc_email, email_valid=fc_email_valid, mailbox_connected=bool(mb_id),
                whatsapp_phone=phone, whatsapp_phone_valid=fc_wa_valid and preferred in ("whatsapp", "both"),
                whatsapp_opt_in_status="opted_out" if window and window[1]=="opted_out" else fc_wa_opt_in,
                whatsapp_window_open=bool(window and window[0]),
                whatsapp_template_ready=bool((template or "").strip()),
            )
            if ch_choice.channel != "none":
                break
            blocked.update(ch_choice.fallback_skipped.values())
        else:
            return AutonomousExecutionResult(
                executed=False, officer_assigned=False, assigned_officer_id=assigned_officer_id,
                selected_contact_id=None, contact_version=None, authority_kind=elig.authority_kind,
                contract_authority_verified=False, channel="none", send_status="NO_LIVE_CHANNEL",
                blockers=sorted(blocked) or ["CONTACT_NOT_ELIGIBLE"], new_case_version=case_ver,
            )

        wo_row = conn.execute(
            """
            SELECT id::text, task_id, incident_id, status, task_revision,
                   officer_reviewed, owning_officer_id, dispatch_dedup_key
            FROM app.v4_work_order_tasks WHERE case_id = %s
              AND (%s::text IS NULL OR task_id = %s)
            ORDER BY updated_at DESC LIMIT 1 FOR UPDATE
            """, (gid, expected_task_id, expected_task_id),
        ).fetchone()
        ready = bool(wo_row and wo_row[3] in ("PLANNED", "READY"))
        if approved_revision is not None:
            checkpoint = t_row[4] if t_row else {}
            ready = bool(
                wo_row and wo_row[3] == "APPROVED_FOR_DISPATCH"
                and wo_row[4] == approved_revision and wo_row[5] and not wo_row[7]
                and assigned_officer_id and wo_row[6] == assigned_officer_id
                and t_row and t_row[3] == "a06:WORK_ORDER_APPROVED"
                and checkpoint.get("work_order_task_id") == expected_task_id
                and checkpoint.get("work_order_revision") == approved_revision
                and checkpoint.get("approved_case_version") == case_ver
                and checkpoint.get("officer_reviewed") is True
            )
        if not ready or not wo_row:
            return AutonomousExecutionResult(
                executed=False, officer_assigned=False, assigned_officer_id=assigned_officer_id,
                selected_contact_id=None, contact_version=None, authority_kind=elig.authority_kind,
                contract_authority_verified=False, channel="none", send_status="TASK_NOT_READY",
                blockers=["TASK_NOT_READY"], new_case_version=case_ver,
            )
        wo_pk, wo_task_id, inc_id, wo_status, wo_rev = wo_row[:5]

        # Step A: Policy-authorized autonomous officer assignment (AI_SYSTEM audit, zero fake approval!)
        officer_assigned_now = False
        new_case_ver = case_ver
        if not assigned_officer_id and selected_officer:
            upd_g = conn.execute(
                """
                UPDATE app.grievances
                SET assigned_officer_id = %s::uuid,
                    status = CASE WHEN status IN ('SUBMITTED','TRIAGE_PENDING') THEN 'ASSIGNED' ELSE status END,
                    version = version + 1,
                    updated_at = now()
                WHERE id = %s::uuid
                  AND assigned_officer_id IS NULL
                  AND version = %s
                RETURNING version
                """,
                (selected_officer, gid, case_ver),
            ).fetchone()
            if upd_g is not None:
                officer_assigned_now = True
                new_case_ver = int(upd_g[0])
                if g_status in ("SUBMITTED", "TRIAGE_PENDING"):
                    conn.execute(
                        """
                        INSERT INTO app.grievance_status_history
                            (grievance_id, from_status, to_status, actor_kind, reason_code, safe_note)
                        VALUES (%s::uuid, %s, 'ASSIGNED', 'system', 'AUTONOMOUS_OFFICER_ASSIGNMENT',
                                'Department agent assigned a responsible officer under current policy.')
                        """, (gid, g_status),
                    )
                conn.execute(
                    """
                    UPDATE app.ai_action_approvals
                    SET status = 'EXPIRED',
                        decision_note = %s,
                        updated_at = now()
                    WHERE grievance_id = %s::uuid
                      AND action_type = 'PROPOSE_ASSIGNMENT'
                      AND status = 'PENDING'
                    """,
                    (f"Superseded by policy-authorized AI_SYSTEM assignment ({policy_ver}).", gid),
                )
                conn.execute(
                    """
                    SELECT event_id, was_inserted
                    FROM app.append_system_audit_event(
                        %s::uuid, 'system'::text, 'AUTONOMOUS_OFFICER_ASSIGNMENT'::text,
                        'app.grievances'::text, %s::text, %s::text, 'SUCCEEDED'::text, %s::jsonb
                    )
                    """,
                    (
                        gid, gid, policy_ver,
                        json.dumps({
                            "authorized_by": "AI_SYSTEM_POLICY",
                            "assigned_officer_id": selected_officer,
                            "authority_kind": elig.authority_kind,
                            "previous_version": case_ver,
                            "new_version": new_case_ver,
                            "sla_preserved": True,
                        }),
                    ),
                )

        if approved_revision is not None:
            conn.execute(
                """UPDATE app.v4_work_order_tasks SET responsible_party_id = %s, updated_at = now()
                   WHERE id = %s::uuid""", (fc_id, wo_pk),
            )
        elif wo_pk and wo_status in {"PLANNED", "READY"}:
            conn.execute(
                """
                UPDATE app.v4_work_order_tasks
                SET owning_officer_id = %s,
                    responsible_party_id = %s,
                    status = 'APPROVED_FOR_DISPATCH',
                    officer_reviewed = false,
                    task_revision = task_revision + 1,
                    updated_at = now()
                WHERE id = %s::uuid
                """,
                (selected_officer, fc_id, wo_pk),
            )
            wo_rev += 1

        wo_pol = resolve_case_evidence_policy(
            department_code=str(dept_code),
            category_id=str(cat_id),
            subcategory=str(subcat or ""),
            case_title=str(title),
            policy_note=cm_policy_note,
        )
        area = ", ".join(dict.fromkeys(str(v).strip() for v in (locality, jur_name) if v))
        subject, body_text = build_autonomous_inspection_email(
            tracking_ref=str(tracking_ref),
            department_code=str(dept_code),
            department_name=str(dept_name),
            category_id=str(cat_id),
            title=str(title),
            locality=area, site_pin=pin.label if pin else None,
            worker=str(fc_name or "Field team"), work_order_id=wo_task_id, priority=str(g_prio),
            sla_due_at=sla_due_at,
            evidence_guidance=wo_pol.missing_proof_guidance,
            policy_version=str(policy_ver),
            contract_authority_verified=elig.contract_authority_verified,
        )

        fwt_idem = f"v4-wo:{wo_task_id}"
        prov = {
            "selection": "DIRECTORY_SCOPE_CAPACITY_AND_DISTANCE",
            "active_inspections": latest_load,
            "has_confirmed_site_pin": pin is not None,
            "document_version_id": str(fc_doc_ver) if fc_doc_ver else None,
            "sheet_name": str(fc_sheet or "DirectDirectory"),
            "row_number": int(fc_row_num or 0),
            "contact_id": fc_id,
            "full_name": str(fc_name or ""),
            "authority_kind": elig.authority_kind,
            "contract_authority_verified": elig.contract_authority_verified,
            "authorized_by": "AI_SYSTEM_POLICY",
        }
        fwt_row = conn.execute(
            """
            INSERT INTO app.field_work_tasks (
                grievance_id, department_id, owner_user_id, owner_role,
                workflow_state, priority, action_required, reason,
                required_evidence, contact_id, contact_document_version_id,
                contact_email_snapshot, contact_provenance_json,
                idempotency_key, created_by
            ) VALUES (
                %s::uuid, %s::uuid, %s::uuid, 'field_team',
                'WAITING_HUMAN_ACTION', %s, %s, %s,
                %s, %s::uuid, %s::uuid, %s, %s::jsonb,
                %s, NULL
            )
            ON CONFLICT (idempotency_key) DO UPDATE
            SET owner_user_id = COALESCE(app.field_work_tasks.owner_user_id, EXCLUDED.owner_user_id),
                contact_id = COALESCE(app.field_work_tasks.contact_id, EXCLUDED.contact_id),
                contact_email_snapshot = COALESCE(app.field_work_tasks.contact_email_snapshot, EXCLUDED.contact_email_snapshot),
                contact_provenance_json = EXCLUDED.contact_provenance_json,
                updated_at = now()
            RETURNING id::text
            """,
            (
                gid, dept_uuid, selected_officer,
                str(g_prio) if str(g_prio) in {"LOW", "MEDIUM", "HIGH", "CRITICAL"} else "MEDIUM",
                f"Policy-authorized field inspection: {str(title)[:180]}",
                f"AI_SYSTEM policy {policy_ver} ({elig.authority_kind})",
                wo_pol.missing_proof_guidance[:400],
                fc_id, fc_doc_ver, fc_email, json.dumps(prov), fwt_idem,
            ),
        ).fetchone()
        fwt_id = str(fwt_row[0])

        if ch_choice.channel == "whatsapp":
            from .autonomous_whatsapp import queue_inspection

            from app.features.whatsapp.templates import build_work_order_content

            content = build_work_order_content(
                tracking_ref=tracking_ref, work_order_id=wo_task_id, department_code=dept_code,
                department_name=dept_name, priority=g_prio, title=" ".join(title.split()),
                broad_locality=" ".join(area.split()), sla_due_at=sla_due_at,
                work_order_title="Inspect the site and report findings and any work completed.",
                evidence_required=wo_pol.missing_proof_guidance,
            )
            location = pin.label if pin else "No confirmed pin. Confirm the site before travel."
            content = content.model_copy(update={"allowed_location": content.allowed_location + "\n" + location})
            return queue_inspection(
                conn, settings, gid=gid, tracking_ref=tracking_ref, dept_uuid=dept_uuid,
                fc_id=fc_id, contact_version=str(fc_doc_ver or "DirectDirectory"),
                task_id=wo_task_id, task_pk=wo_pk, task_revision=wo_rev,
                incident_id=inc_id, field_task_id=fwt_id, epoch=epoch, version=new_case_ver,
                content=content, site_coordinates=pin.coordinates if pin else None,
                officer=selected_officer, assigned_now=officer_assigned_now,
                policy_version=policy_ver, phone=phone,
            )

        # Idempotent outbound email record (never duplicate!)
        out_idem = f"v4-auto-disp:{gid}:e{epoch}:{wo_task_id}"
        if approved_revision is not None:
            out_idem += f":approved:{approved_revision}"
        existing_out = conn.execute(
            """
            SELECT id::text, rfc822_message_id, send_status, provider_message_id, provider_thread_id
            FROM app.department_email_outbound
            WHERE idempotency_key = %s
            LIMIT 1
            """,
            (out_idem,),
        ).fetchone()
        if existing_out is not None:
            outbound_id = str(existing_out[0])
            rfc822_id = str(existing_out[1])
        else:
            rfc822_id = generate_rfc822_message_id()
            out_row = conn.execute(
                """
                INSERT INTO app.department_email_outbound (
                    mailbox_connection_id, department_id, grievance_id,
                    recipient_email, subject, body_text, rfc822_message_id,
                    idempotency_key, send_status, created_by_user_id
                ) VALUES (
                    %s::uuid, %s::uuid, %s::uuid,
                    %s, %s, %s, %s,
                    %s, 'APPROVED', NULL
                )
                RETURNING id::text
                """,
                (mb_id, dept_uuid, gid, fc_email, subject, body_text, rfc822_id, out_idem),
            ).fetchone()
            outbound_id = str(out_row[0])

        comm_idem = f"fw-out-{outbound_id}"
        comm_row = conn.execute(
            """
            INSERT INTO app.field_work_communications (
                field_work_task_id, grievance_id, department_id,
                direction, delivery_status, contact_document_version_id,
                contact_sheet, contact_row_number, recipient_email,
                subject, body_text, rfc822_message_id, outbound_email_id,
                interpretation_summary, idempotency_key, created_by,
                channel, provider, case_epoch
            ) VALUES (
                %s::uuid, %s::uuid, %s::uuid,
                'outbound', 'DRAFT', %s::uuid,
                %s, %s, %s,
                %s, %s, %s, %s::uuid,
                %s, %s, NULL,
                'email', 'gmail', %s
            )
            ON CONFLICT (idempotency_key) DO UPDATE
            SET updated_at = app.field_work_communications.updated_at
            RETURNING id::text
            """,
            (
                fwt_id, gid, dept_uuid, fc_doc_ver,
                str(fc_sheet or "DirectDirectory"), int(fc_row_num or 0), fc_email,
                subject, body_text, rfc822_id, outbound_id,
                json.dumps({
                    "contact_id": fc_id,
                    "authority_kind": elig.authority_kind,
                    "contract_authority_verified": elig.contract_authority_verified,
                    "authorized_by": "AI_SYSTEM_POLICY",
                }),
                comm_idem, epoch,
            ),
        ).fetchone()
        comm_id = str(comm_row[0])

        prepared = {
            "gid": gid, "tracking_ref": str(tracking_ref), "dept_uuid": str(dept_uuid),
            "inc_id": inc_id, "thread_id": thread_id, "epoch": epoch,
            "wo_pk": wo_pk, "wo_task_id": wo_task_id, "wo_rev": wo_rev,
            "fwt_id": fwt_id, "outbound_id": outbound_id, "comm_id": comm_id,
            "rfc822_id": rfc822_id, "fc_id": fc_id,
            "fc_ver": str(fc_doc_ver) if fc_doc_ver else "DirectDirectory",
            "fc_email": str(fc_email), "subject": subject, "body_text": body_text,
            "policy_ver": str(policy_ver), "send_mode": ch_choice.send_mode,
            "selected_officer": selected_officer, "officer_assigned_now": officer_assigned_now,
            "new_case_ver": new_case_ver, "elig": elig,
            "fallback_skipped": ch_choice.fallback_skipped,
        }

    assert prepared is not None
    # Step C: Dispatch OUTSIDE DB transaction through canonical Gmail gateway (no duplicate send!)
    from fastapi import HTTPException

    svc = email_service or build_department_email_service(settings)
    try:
        sent_view = svc.execute_policy_authorized_email_send(
            UUID(prepared["outbound_id"]),
            policy_version=prepared["policy_ver"],
        )
    except HTTPException as exc:
        return AutonomousExecutionResult(
            executed=False,
            officer_assigned=prepared["officer_assigned_now"],
            assigned_officer_id=prepared["selected_officer"],
            selected_contact_id=prepared["fc_id"],
            contact_version=prepared["fc_ver"],
            authority_kind=prepared["elig"].authority_kind,
            contract_authority_verified=prepared["elig"].contract_authority_verified,
            channel="email",
            send_status=f"BLOCKED_HTTP_{exc.status_code}",
            outbound_email_id=prepared["outbound_id"],
            field_work_task_id=prepared["fwt_id"],
            work_order_task_id=prepared["wo_task_id"],
            new_case_version=prepared["new_case_ver"],
            blockers=[str(exc.detail)[:240]],
            sla_preserved=True,
        )
    send_ok = sent_view.send_status in {"SENT", "RECONCILED_ALREADY_SENT"}
    disp_dedup = f"disp:{prepared['gid']}:{prepared['outbound_id']}"
    digest = hashlib.sha256(
        f"{prepared['wo_task_id']}|{prepared['fc_email']}|{prepared['fc_ver']}|v1|{prepared['subject']}|{prepared['body_text']}".encode()
    ).hexdigest()

    # Step D: Persist receipts, dispatch record, AI_SYSTEM audit & ONE shared durable wait!
    with open_tx() as conn:
        conn.execute(
            """
            UPDATE app.field_work_communications
            SET delivery_status = %s,
                provider_message_id = COALESCE(%s, provider_message_id),
                provider_thread_id = COALESCE(%s, provider_thread_id),
                sent_at = CASE WHEN %s THEN COALESCE(sent_at, now()) ELSE sent_at END,
                updated_at = now()
            WHERE id = %s::uuid
            """,
            (
                "SENT" if send_ok else sent_view.send_status,
                sent_view.provider_message_id,
                sent_view.provider_thread_id,
                send_ok,
                prepared["comm_id"],
            ),
        )
        d_row = conn.execute(
            """
            INSERT INTO app.v4_dispatch_records (
                work_order_id, task_id, case_id, incident_id, department_id,
                dispatch_dedup_key, responsible_party_id, recipient_email,
                contact_version, message_version, message_digest,
                send_mode, send_status, rfc822_message_id,
                provider_message_id, provider_thread_id,
                ack_due_at, commitment_due_at, error_code, error_detail,
                pinned_epoch, pinned_task_revision, channel
            ) VALUES (
                %s, %s, %s, %s, %s,
                %s, %s, %s,
                %s, 'v1', %s,
                %s, %s, %s,
                %s, %s,
                %s, %s, %s, %s,
                %s, %s, 'email'
            )
            ON CONFLICT (dispatch_dedup_key) DO UPDATE
            SET send_status = EXCLUDED.send_status,
                provider_message_id = COALESCE(EXCLUDED.provider_message_id, app.v4_dispatch_records.provider_message_id),
                provider_thread_id = COALESCE(EXCLUDED.provider_thread_id, app.v4_dispatch_records.provider_thread_id),
                updated_at = now()
            RETURNING id::text
            """,
            (
                prepared["wo_task_id"], prepared["wo_task_id"], prepared["gid"],
                prepared["inc_id"], prepared["dept_uuid"], disp_dedup,
                prepared["fc_id"], prepared["fc_email"], prepared["fc_ver"],
                digest, prepared["send_mode"], sent_view.send_status,
                prepared["rfc822_id"], sent_view.provider_message_id,
                sent_view.provider_thread_id,
                ack_due_at if send_ok else None, commitment_due_at if send_ok else None,
                sent_view.error_code, sent_view.error_detail,
                prepared["epoch"], prepared["wo_rev"],
            ),
        ).fetchone()
        dispatch_id = str(d_row[0])

        conn.execute(
            "UPDATE app.field_work_communications SET dispatch_id = %s::uuid, updated_at = now() WHERE id = %s::uuid",
            (dispatch_id, prepared["comm_id"]),
        )
        if send_ok and prepared["fwt_id"]:
            conn.execute(
                """
                UPDATE app.field_work_tasks
                SET workflow_state = CASE
                        WHEN workflow_state IN ('READY_FOR_VERIFICATION','COMPLETED','CANCELLED')
                        THEN workflow_state
                        ELSE 'WAITING_FIELD_RESPONSE'
                    END,
                    outbound_email_id = %s::uuid,
                    provider_thread_id = COALESCE(%s, provider_thread_id),
                    due_at = COALESCE(due_at, %s),
                    reminder_next_at = COALESCE(reminder_next_at, %s),
                    updated_at = now()
                WHERE id = %s::uuid
                """,
                (prepared["outbound_id"], sent_view.provider_thread_id, commitment_due_at, ack_due_at, prepared["fwt_id"]),
            )
        if send_ok and prepared["wo_pk"]:
            conn.execute(
                """
                UPDATE app.v4_work_order_tasks
                SET status = 'DISPATCHED',
                    dispatch_dedup_key = %s,
                    updated_at = now()
                WHERE id = %s::uuid
                """,
                (disp_dedup, prepared["wo_pk"]),
            )
            conn.execute(
                """
                INSERT INTO app.v4_work_order_events (
                    work_order_task_pk, event_kind, actor_id, note, event_payload
                ) VALUES (%s::uuid, 'dispatch.sent_autonomous', 'ai_system_policy', %s, %s::jsonb)
                """,
                (
                    prepared["wo_pk"],
                    f"Policy-authorized ({prepared['policy_ver']}) inspection request sent via {prepared['send_mode']} (NOT a legal contract award).",
                    json.dumps({
                        "dispatch_id": dispatch_id,
                        "outbound_email_id": prepared["outbound_id"],
                        "provider_message_id": sent_view.provider_message_id,
                        "provider_thread_id": sent_view.provider_thread_id,
                        "authority_kind": prepared["elig"].authority_kind,
                        "contract_authority_verified": prepared["elig"].contract_authority_verified,
                        "authorized_by": "AI_SYSTEM_POLICY",
                        "fallback_skipped": prepared["fallback_skipped"],
                    }),
                ),
            )

        conn.execute(
            """
            SELECT event_id, was_inserted
            FROM app.append_system_audit_event(
                %s::uuid, 'system'::text, 'AUTONOMOUS_INSPECTION_DISPATCH'::text,
                'app.v4_dispatch_records'::text, %s::text, %s::text, %s::text, %s::jsonb
            )
            """,
            (
                prepared["gid"], dispatch_id, prepared["policy_ver"],
                "SUCCEEDED" if send_ok else "FAILED",
                json.dumps({
                    "authorized_by": "AI_SYSTEM_POLICY",
                    "channel": "email",
                    "send_mode": prepared["send_mode"],
                    "send_status": sent_view.send_status,
                    "provider_message_id": sent_view.provider_message_id,
                    "contact_id": prepared["fc_id"],
                    "authority_kind": prepared["elig"].authority_kind,
                    "contract_authority_verified": prepared["elig"].contract_authority_verified,
                    "sla_preserved": True,
                }),
            ),
        )

        # The workflow worker persists the checkpoint and the single correlated wait.
        next_cursor = "a07:AWAITING_FIELD_RESPONSE" if send_ok else "a07:DISPATCH_FAILED"

    return AutonomousExecutionResult(
        executed=send_ok,
        officer_assigned=prepared["officer_assigned_now"],
        assigned_officer_id=prepared["selected_officer"],
        selected_contact_id=prepared["fc_id"],
        contact_version=prepared["fc_ver"],
        authority_kind=prepared["elig"].authority_kind,
        contract_authority_verified=prepared["elig"].contract_authority_verified,
        channel="email",
        send_status=sent_view.send_status,
        outbound_email_id=prepared["outbound_id"],
        dispatch_id=dispatch_id,
        provider_message_id=sent_view.provider_message_id,
        provider_thread_id=sent_view.provider_thread_id,
        field_work_task_id=prepared["fwt_id"],
        work_order_task_id=prepared["wo_task_id"],
        new_case_version=prepared["new_case_ver"],
        thread_cursor=next_cursor,
        wake_at=ack_due_at if send_ok else None,
        policy_version=prepared["policy_ver"],
        wait_event_kind="contractor.reply_correlated" if send_ok else "OFFICER_WORK_ORDER_APPROVAL",
        sla_preserved=True,
    )
