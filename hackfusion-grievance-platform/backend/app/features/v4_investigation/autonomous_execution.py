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
            if allow and email.strip().lower() not in allow:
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
) -> tuple[str, str]:
    """Build honest, case-grounded inspection coordination email (never claims contract award)."""
    subject = f"[{tracking_ref}] Field Inspection Request - {title[:90]}"
    sla_txt = sla_due_at.strftime("%Y-%m-%d %H:%M UTC") if sla_due_at else "Per department SLA"
    auth_note = (
        "Authorized under verified contractor registry."
        if contract_authority_verified
        else (
            "IMPORTANT: This is a field inspection and coordination request sent to a "
            "verified directory contact — it is NOT a legal contract award or payment authorization."
        )
    )
    body = (
        f"LOKSUNO | AUTOMATED FIELD INSPECTION & COORDINATION REQUEST\n"
        f"Case Reference: {tracking_ref}\n"
        f"Department: {department_name} ({department_code})\n"
        f"Category: {category_id}\n"
        f"Reported Area: {locality or 'See department portal'}\n"
        f"SLA Deadline: {sla_txt}\n"
        f"Authorization: Policy-authorized AI_SYSTEM ({policy_version})\n\n"
        f"Reported Issue:\n{title}\n\n"
        f"{auth_note}\n\n"
        "Requested Action:\n"
        "1. Reply to this email confirming receipt and your estimated inspection time (ETA).\n"
        "2. Inspect the site and report actual findings, root cause, and proposed corrective action.\n"
        f"3. Evidence expected before closure: {evidence_guidance}\n\n"
        "Please keep this thread subject intact so your reply links automatically to the case. "
        "Do not treat this email alone as closure confirmation."
    )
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


def _load_local_require_review(conn: Any, *, category_id: str, taluka_name: str | None) -> bool:
    if not taluka_name:
        return False
    try:
        conn.execute("SAVEPOINT v4_auto_lr_sp;")
        row = conn.execute(
            """
            SELECT require_review
            FROM app.policy_local_rules
            WHERE category_id = %s AND lower(taluka_name) = lower(%s)
            ORDER BY updated_at DESC
            LIMIT 1
            """,
            (category_id, taluka_name.strip()),
        ).fetchone()
        conn.execute("RELEASE SAVEPOINT v4_auto_lr_sp;")
        return bool(row[0]) if row is not None else False
    except Exception:
        try:
            conn.execute("ROLLBACK TO SAVEPOINT v4_auto_lr_sp;")
        except Exception:
            pass
        return False


def execute_policy_authorized_autonomous_flow(
    settings: Settings,
    *,
    grievance_id: str,
    expected_case_version: int | None = None,
    expected_epoch: int | None = None,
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

        local_rev = _load_local_require_review(conn, category_id=str(cat_id), taluka_name=jur_name)
        ptr, _ = load_active_policy_pointer_safely(conn)
        policy_ver = str(ptr.version_tag) if ptr is not None else None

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
        cp = (
            json.loads(t_row[4])
            if (t_row and isinstance(t_row[4], str))
            else (dict(t_row[4]) if (t_row and isinstance(t_row[4], dict)) else {})
        )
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
        if not selected_officer:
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
                  AND sa.role IN ('officer', 'admin')
                  AND (sa.expires_at IS NULL OR sa.expires_at > now())
                  AND COALESCE(sa.availability_status, 'AVAILABLE') = 'AVAILABLE'
                  AND (
                      (%s::uuid IS NULL AND sa.jurisdiction_id IS NULL)
                      OR (%s::uuid IS NOT NULL AND (sa.jurisdiction_id = %s::uuid OR sa.jurisdiction_id IS NULL))
                  )
                ORDER BY wl ASC, sa.user_id ASC
                LIMIT 1
                """,
                (dept_uuid, dept_uuid, jur_uuid, jur_uuid, jur_uuid),
            ).fetchone()
            selected_officer = str(off_row[0]) if off_row else None

        # Check Group 4 verified coordination contacts & separate contract authority!
        coord_contacts = eligible_coordination_contacts_in_tx(
            conn,
            department_id=str(dept_uuid),
            jurisdiction_id=str(jur_uuid) if jur_uuid else None,
            category_id=str(cat_id),
        )
        # Canonical contractor directory is app.field_contacts (INSPECTION_COORDINATION).
        # Separate empty v4_contractor_providers / v4_contractor_contracts tables were retired.
        has_contract_auth = False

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
            has_verified_contract_authority=has_contract_auth,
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

        # Pick verified coordination contact (honor preferred_contact_id strictly within verified pool,
        # otherwise load-balance across department contractors preferring active live channels & lowest open tasks!).
        chosen_contact = None
        if preferred_contact_id:
            chosen_contact = next((c for c in coord_contacts if str(c.id) == str(preferred_contact_id)), None)
            if chosen_contact is None:
                return AutonomousExecutionResult(
                    executed=False, officer_assigned=False, assigned_officer_id=assigned_officer_id,
                    selected_contact_id=None, contact_version=None, authority_kind=elig.authority_kind,
                    contract_authority_verified=elig.contract_authority_verified,
                    channel="none", send_status="CONTACT_NOT_ELIGIBLE",
                    blockers=["PREFERRED_CONTACT_NOT_VERIFIED_IN_SCOPE"], new_case_version=case_ver,
                )
        else:
            from app.features.whatsapp.repository import _is_within_24h_service_window

            wa_from_addr = (
                (getattr(settings, "meta_whatsapp_phone_number_id", "") or "").strip()
                or (getattr(settings, "meta_whatsapp_display_number", "") or "").strip()
            )
            mb_connected_row = conn.execute(
                """
                SELECT status FROM app.department_mailbox_connections
                WHERE department_id = %s::uuid
                ORDER BY updated_at DESC LIMIT 1
                """,
                (str(dept_uuid),),
            ).fetchone()
            dept_mb_ok = bool(mb_connected_row and str(mb_connected_row[0]) == "connected")
            cand_ids = [str(c.id) for c in coord_contacts]
            load_rows = conn.execute(
                """
                SELECT fc.id::text,
                       (SELECT count(*)::int FROM app.field_work_tasks fwt
                        WHERE fwt.contact_id = fc.id
                          AND fwt.workflow_state NOT IN ('COMPLETED','CANCELLED')) AS open_tasks,
                       fc.max_concurrent_work_orders,
                       fc.whatsapp_phone, fc.whatsapp_phone_valid,
                       fc.whatsapp_opt_in_status, fc.allowed_channels,
                       fc.email, fc.email_valid
                FROM app.field_contacts fc
                WHERE fc.id::text = ANY(%s)
                  AND fc.is_active = true
                  AND fc.verification_status = 'VERIFIED'
                  AND fc.availability_status = 'AVAILABLE'
                """,
                (cand_ids,),
            ).fetchall()
            ranked: list[tuple[tuple[int, int, str], Any]] = []
            c_by_id = {str(c.id): c for c in coord_contacts}
            for lr in load_rows:
                cid_s, open_cnt, max_wo, w_ph, w_ok, w_opt, a_ch_raw, e_addr, e_ok = lr
                if int(open_cnt or 0) >= int(max_wo or 8):
                    continue
                a_set = {
                    str(x).strip().lower()
                    for x in (
                        a_ch_raw
                        if isinstance(a_ch_raw, list)
                        else (json.loads(a_ch_raw) if isinstance(a_ch_raw, str) else [])
                    )
                }
                wa_win = False
                if w_ph and w_ok and str(w_opt or "").lower() == "opted_in" and "whatsapp" in a_set and wa_from_addr:
                    wa_win = bool(
                        _is_within_24h_service_window(conn, from_address=wa_from_addr, recipient_e164=str(w_ph))
                        and is_recipient_allowlisted(settings, str(w_ph))
                    )
                em_ok = bool(dept_mb_ok and e_addr and e_ok and "email" in a_set)
                # Rank: 0 = opted-in open-window WA, 1 = connected Gmail, 2 = fallback lowest load.
                ch_rank = 0 if wa_win else (1 if em_ok else 2)
                ranked.append(((ch_rank, int(open_cnt or 0), str(cid_s)), c_by_id[str(cid_s)]))
            if ranked:
                ranked.sort(key=lambda item: item[0])
                chosen_contact = ranked[0][1]
            else:
                chosen_contact = coord_contacts[0]

        fc_row = conn.execute(
            """
            SELECT id::text, document_version_id::text, sheet_name, row_number,
                   full_name, email, email_valid, whatsapp_phone, whatsapp_phone_valid,
                   whatsapp_opt_in_status, allowed_channels, preferred_channel
            FROM app.field_contacts
            WHERE id = %s::uuid AND is_active = true
              AND department_id = %s::uuid
              AND jurisdiction_id = %s::uuid
              AND verification_status = 'VERIFIED'
              AND availability_status = 'AVAILABLE'
            FOR UPDATE
            """,
            (str(chosen_contact.id), str(dept_uuid), str(jur_uuid)),
        ).fetchone()
        if fc_row is None:
            return AutonomousExecutionResult(
                executed=False, officer_assigned=False, assigned_officer_id=assigned_officer_id,
                selected_contact_id=str(chosen_contact.id), contact_version=None,
                authority_kind="NONE", contract_authority_verified=False,
                channel="none", send_status="CONTACT_CHANGED_AT_DISPATCH",
                blockers=["CONTACT_FAILED_DISPATCH_RECHECK"], new_case_version=case_ver,
            )

        (
            fc_id, fc_doc_ver, fc_sheet, fc_row_num,
            fc_name, fc_email, fc_email_valid, fc_wa_phone, fc_wa_valid,
            fc_wa_opt_in, fc_allowed_raw, _fc_pref,
        ) = fc_row
        allowed_ch = (
            list(fc_allowed_raw)
            if isinstance(fc_allowed_raw, list)
            else (json.loads(fc_allowed_raw) if isinstance(fc_allowed_raw, str) else ["email"])
        )

        mb_row = conn.execute(
            """
            SELECT id::text, status, email_address
            FROM app.department_mailbox_connections
            WHERE department_id = %s::uuid
            ORDER BY updated_at DESC
            LIMIT 1
            """,
            (str(dept_uuid),),
        ).fetchone()
        mb_id = str(mb_row[0]) if mb_row else None
        mb_connected = bool(mb_row and str(mb_row[1]) == "connected")

        from app.features.whatsapp.repository import _is_within_24h_service_window

        wa_from_addr = (
            (getattr(settings, "meta_whatsapp_phone_number_id", "") or "").strip()
            or (getattr(settings, "meta_whatsapp_display_number", "") or "").strip()
        )
        wa_window_open = bool(
            fc_wa_phone
            and fc_wa_valid
            and wa_from_addr
            and _is_within_24h_service_window(conn, from_address=wa_from_addr, recipient_e164=str(fc_wa_phone))
        )
        wa_template_ready = bool(
            (getattr(settings, "meta_whatsapp_template_contractor_name", "") or "").strip()
            if str(getattr(settings, "whatsapp_provider", "") or "").strip().lower() == "meta_cloud"
            else (getattr(settings, "twilio_whatsapp_template_contractor_sid", "") or "").strip()
        )
        ch_choice = select_autonomous_dispatch_channel(
            settings,
            allowed_channels=allowed_ch,
            email=fc_email,
            email_valid=bool(fc_email_valid),
            mailbox_connected=mb_connected,
            whatsapp_phone=fc_wa_phone,
            whatsapp_phone_valid=bool(fc_wa_valid),
            whatsapp_opt_in_status=fc_wa_opt_in,
            whatsapp_window_open=wa_window_open,
            whatsapp_template_ready=wa_template_ready,
        )
        if ch_choice.channel == "none":
            return AutonomousExecutionResult(
                executed=False, officer_assigned=False, assigned_officer_id=assigned_officer_id,
                selected_contact_id=fc_id, contact_version=str(fc_doc_ver or "DirectDirectory"),
                authority_kind=elig.authority_kind,
                contract_authority_verified=elig.contract_authority_verified,
                channel="none", send_status="NO_LIVE_CHANNEL",
                blockers=list(ch_choice.fallback_skipped.values()),
                new_case_version=case_ver,
            )

        # Step A: Policy-authorized autonomous officer assignment (AI_SYSTEM audit, zero fake approval!)
        officer_assigned_now = False
        new_case_ver = case_ver
        if not assigned_officer_id and selected_officer:
            upd_g = conn.execute(
                """
                UPDATE app.grievances
                SET assigned_officer_id = %s::uuid,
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

        # Step B: Reuse canonical v4_work_order_tasks + field_work_tasks (NO parallel work order!)
        wo_row = conn.execute(
            """
            SELECT id::text, task_id, incident_id, status, task_revision
            FROM app.v4_work_order_tasks
            WHERE case_id = %s
            ORDER BY updated_at DESC
            LIMIT 1
            FOR UPDATE
            """,
            (gid,),
        ).fetchone()
        wo_pk = str(wo_row[0]) if wo_row else None
        wo_task_id = str(wo_row[1]) if wo_row else f"wo-internal-{tracking_ref}-e{epoch}"
        inc_id = str(wo_row[2]) if (wo_row and wo_row[2]) else None
        wo_status = str(wo_row[3]) if wo_row else "PLANNED"
        wo_rev = int(wo_row[4]) if (wo_row and wo_row[4] is not None) else 1

        if wo_pk and wo_status in {"PLANNED", "READY"}:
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
        subject, body_text = build_autonomous_inspection_email(
            tracking_ref=str(tracking_ref),
            department_code=str(dept_code),
            department_name=str(dept_name),
            category_id=str(cat_id),
            title=str(title),
            locality=str(locality or jur_name or ""),
            sla_due_at=sla_due_at,
            evidence_guidance=wo_pol.missing_proof_guidance,
            policy_version=str(policy_ver),
            contract_authority_verified=elig.contract_authority_verified,
        )

        fwt_idem = f"v4-wo:{wo_task_id}"
        prov = {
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

        # Idempotent outbound email record (ONLY when channel == 'email' — never fake an email row for WhatsApp!)
        outbound_id: str | None = None
        rfc822_id: str | None = None
        if ch_choice.channel == "email":
            out_idem = f"v4-auto-disp:{gid}:e{epoch}:{wo_task_id}"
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
        else:
            comm_idem = f"fw-wa-auto-{gid}-e{epoch}-{wo_task_id}"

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
                %s, %s, %s
            )
            ON CONFLICT (idempotency_key) DO UPDATE
            SET updated_at = app.field_work_communications.updated_at
            RETURNING id::text
            """,
            (
                fwt_id, gid, dept_uuid, fc_doc_ver,
                str(fc_sheet or "DirectDirectory"), int(fc_row_num or 0),
                fc_email if ch_choice.channel == "email" else None,
                subject, body_text, rfc822_id, outbound_id,
                json.dumps({
                    "contact_id": fc_id,
                    "authority_kind": elig.authority_kind,
                    "contract_authority_verified": elig.contract_authority_verified,
                    "authorized_by": "AI_SYSTEM_POLICY",
                    "channel": ch_choice.channel,
                }),
                comm_idem,
                ch_choice.channel,
                "gmail" if ch_choice.channel == "email" else str(getattr(settings, "whatsapp_provider", "meta_cloud") or "meta_cloud"),
                epoch,
            ),
        ).fetchone()
        comm_id = str(comm_row[0])

        prepared = {
            "gid": gid, "tracking_ref": str(tracking_ref), "dept_uuid": str(dept_uuid),
            "inc_id": inc_id, "thread_id": thread_id, "epoch": epoch, "cp": cp,
            "wo_pk": wo_pk, "wo_task_id": wo_task_id, "wo_rev": wo_rev,
            "fwt_id": fwt_id, "outbound_id": outbound_id, "comm_id": comm_id,
            "comm_idem": comm_idem,
            "rfc822_id": rfc822_id, "fc_id": fc_id,
            "fc_ver": str(fc_doc_ver) if fc_doc_ver else "DirectDirectory",
            "fc_email": str(fc_email or ""), "fc_wa_phone": str(fc_wa_phone or ""),
            "subject": subject, "body_text": body_text,
            "policy_ver": str(policy_ver), "channel": ch_choice.channel,
            "send_mode": ch_choice.send_mode,
            "selected_officer": selected_officer, "officer_assigned_now": officer_assigned_now,
            "new_case_ver": new_case_ver, "elig": elig,
            "fallback_skipped": ch_choice.fallback_skipped,
        }

    assert prepared is not None
    # Step C: Dispatch OUTSIDE DB transaction through canonical gateway (no duplicate send!)
    from fastapi import HTTPException

    if prepared["channel"] == "whatsapp":
        from app.features.operations_intelligence.controls import is_channel_blocked
        from app.features.whatsapp.schemas import OutboundWhatsAppRequest
        from app.features.whatsapp.service import is_whatsapp_allowlisted_override_active
        from app.features.whatsapp.transport import HttpxMetaCloudWhatsAppTransport
        from app.features.work_orders.policy_incident_adapter import resolve_server_lab_mock_mode

        paused, pcode = is_channel_blocked(settings, "WHATSAPP")
        if paused:
            return AutonomousExecutionResult(
                executed=False, officer_assigned=prepared["officer_assigned_now"],
                assigned_officer_id=prepared["selected_officer"], selected_contact_id=prepared["fc_id"],
                contact_version=prepared["fc_ver"], authority_kind=prepared["elig"].authority_kind,
                contract_authority_verified=prepared["elig"].contract_authority_verified,
                channel="whatsapp", send_status="CHANNEL_PAUSED",
                field_work_task_id=prepared["fwt_id"], work_order_task_id=prepared["wo_task_id"],
                new_case_version=prepared["new_case_ver"], blockers=[pcode or "CHANNEL_PAUSED"],
            )
        if resolve_server_lab_mock_mode(settings) and not is_whatsapp_allowlisted_override_active(settings):
            return AutonomousExecutionResult(
                executed=False, officer_assigned=prepared["officer_assigned_now"],
                assigned_officer_id=prepared["selected_officer"], selected_contact_id=prepared["fc_id"],
                contact_version=prepared["fc_ver"], authority_kind=prepared["elig"].authority_kind,
                contract_authority_verified=prepared["elig"].contract_authority_verified,
                channel="whatsapp", send_status="STRICT_PROFILE_BLOCKED",
                field_work_task_id=prepared["fwt_id"], work_order_task_id=prepared["wo_task_id"],
                new_case_version=prepared["new_case_ver"], blockers=["STRICT_PROFILE_BLOCKED"],
            )
        wa_res = HttpxMetaCloudWhatsAppTransport(settings).send_message(
            OutboundWhatsAppRequest(
                idempotency_key=prepared["comm_idem"],
                to_e164=prepared["fc_wa_phone"],
                body_text=prepared["body_text"][:1600],
                flow_kind="contractor_coordination",
                within_24h_window=True,
            )
        )
        send_ok = bool(wa_res.ok)
        send_status_str = "SENT" if send_ok else "FAILED"
        provider_msg_id = wa_res.provider_message_sid
        provider_thr_id = None
        send_err_code = wa_res.error_code
        send_err_detail = getattr(wa_res, "error_detail", None)
        disp_dedup = f"disp-wa:{prepared['gid']}:{prepared['comm_idem']}"
        digest = hashlib.sha256(
            f"{prepared['wo_task_id']}|{prepared['fc_wa_phone']}|{prepared['fc_ver']}|v1|{prepared['body_text']}".encode()
        ).hexdigest()
    else:
        svc = email_service or build_department_email_service(settings)
        try:
            sent_view = svc.execute_policy_authorized_email_send(
                UUID(str(prepared["outbound_id"])),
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
        send_status_str = sent_view.send_status
        provider_msg_id = sent_view.provider_message_id
        provider_thr_id = sent_view.provider_thread_id
        send_err_code = sent_view.error_code
        send_err_detail = sent_view.error_detail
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
                "SENT" if send_ok else send_status_str,
                provider_msg_id,
                provider_thr_id,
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
                %s, %s, %s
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
                prepared["fc_id"], prepared["fc_email"] if prepared["channel"] == "email" else None, prepared["fc_ver"],
                digest, prepared["send_mode"], send_status_str,
                prepared["rfc822_id"], provider_msg_id,
                provider_thr_id,
                ack_due_at if send_ok else None, commitment_due_at if send_ok else None,
                send_err_code, send_err_detail,
                prepared["epoch"], prepared["wo_rev"], prepared["channel"],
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
                    provider_thread_id = COALESCE(%s, provider_thread_id),
                    due_at = COALESCE(due_at, %s),
                    reminder_next_at = COALESCE(reminder_next_at, %s),
                    updated_at = now()
                WHERE id = %s::uuid
                """,
                (provider_thr_id, commitment_due_at, ack_due_at, prepared["fwt_id"]),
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
                        "provider_message_id": provider_msg_id,
                        "provider_thread_id": provider_thr_id,
                        "channel": prepared["channel"],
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
                    "channel": prepared["channel"],
                    "send_mode": prepared["send_mode"],
                    "send_status": send_status_str,
                    "provider_message_id": provider_msg_id,
                    "contact_id": prepared["fc_id"],
                    "authority_kind": prepared["elig"].authority_kind,
                    "contract_authority_verified": prepared["elig"].contract_authority_verified,
                    "sla_preserved": True,
                }),
            ),
        )

        # Transition ONE canonical durable wait (cancel old OFFICER_WORK_ORDER_APPROVAL wait!)
        next_cursor = "a07:AWAITING_FIELD_RESPONSE" if send_ok else "a07:DISPATCH_FAILED"
        if prepared["thread_id"] and send_ok:
            conn.execute(
                """
                UPDATE app.v4_workflow_waits
                SET status = 'CANCELLED'
                WHERE thread_id = %s::uuid
                  AND status = 'WAITING'
                  AND resume_event_kind = 'OFFICER_WORK_ORDER_APPROVAL'
                """,
                (prepared["thread_id"],),
            )
            existing_wait = conn.execute(
                """
                SELECT id::text
                FROM app.v4_workflow_waits
                WHERE thread_id = %s::uuid
                  AND status = 'WAITING'
                  AND resume_event_kind = 'contractor.reply_correlated'
                LIMIT 1
                """,
                (prepared["thread_id"],),
            ).fetchone()
            if existing_wait is None:
                conn.execute(
                    """
                    INSERT INTO app.v4_workflow_waits (
                        thread_id, case_id, incident_id, wait_kind,
                        resume_event_kind, pinned_epoch, pinned_graph_revision,
                        wake_at, status, task_id, dispatch_id
                    ) VALUES (
                        %s::uuid, %s, %s, 'EVENT_OR_TIMER',
                        'contractor.reply_correlated', %s, 'v4-a07-dispatch-prep-v1',
                        %s, 'WAITING', %s, %s
                    )
                    """,
                    (
                        prepared["thread_id"], prepared["gid"], prepared["inc_id"],
                        prepared["epoch"], ack_due_at, prepared["wo_task_id"], dispatch_id,
                    ),
                )
            new_cp = dict(prepared["cp"])
            new_cp.update({
                "dispatch_state": "AWAITING_FIELD_RESPONSE",
                "work_order_status": "DISPATCHED",
                "assigned_officer_id": prepared["selected_officer"],
                "autonomous_policy_version": prepared["policy_ver"],
                "autonomous_authority_kind": prepared["elig"].authority_kind,
                "contract_authority_verified": prepared["elig"].contract_authority_verified,
                "dispatch_channel": prepared["channel"],
                "dispatch_id": dispatch_id,
                "outbound_email_id": prepared["outbound_id"],
                "provider_message_id": provider_msg_id,
                "provider_thread_id": provider_thr_id,
                "external_dispatch_allowed": True,
                "blocker_summary": "",
                "next_permitted_action": "AWAIT_FIELD_REPLY_AND_EVIDENCE",
            })
            conn.execute(
                """
                UPDATE app.v4_workflow_threads
                SET pinned_graph_revision = 'v4-a07-dispatch-prep-v1',
                    checkpoint_cursor = %s,
                    checkpoint_payload = %s::jsonb,
                    status = 'WAITING',
                    revision = revision + 1,
                    updated_at = now()
                WHERE id = %s::uuid
                """,
                (next_cursor, json.dumps(new_cp), prepared["thread_id"]),
            )

    return AutonomousExecutionResult(
        executed=send_ok,
        officer_assigned=prepared["officer_assigned_now"],
        assigned_officer_id=prepared["selected_officer"],
        selected_contact_id=prepared["fc_id"],
        contact_version=prepared["fc_ver"],
        authority_kind=prepared["elig"].authority_kind,
        contract_authority_verified=prepared["elig"].contract_authority_verified,
        channel=prepared["channel"],
        send_status=send_status_str,
        outbound_email_id=prepared["outbound_id"],
        dispatch_id=dispatch_id,
        provider_message_id=provider_msg_id,
        provider_thread_id=provider_thr_id,
        field_work_task_id=prepared["fwt_id"],
        work_order_task_id=prepared["wo_task_id"],
        new_case_version=prepared["new_case_ver"],
        thread_cursor=next_cursor,
        wait_event_kind="contractor.reply_correlated" if send_ok else "OFFICER_WORK_ORDER_APPROVAL",
        sla_preserved=True,
    )
