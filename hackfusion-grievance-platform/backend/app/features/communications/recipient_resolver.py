"""Database-backed dynamic recipient resolution for production LokSuno communications.

Resolves ONLY authoritative, verified, eligible recipients directly from PostgreSQL:
  - Citizens: `app.grievances` -> `app.resolve_notification_contact(citizen_user_id)`
  - Officers/Staff: active `app.grievance_assignments` / `app.grievances.assigned_officer_id`
                    -> active non-expired `app.staff_assignments`
  - Field delegates: `app.field_delegations` -> active `app.staff_assignments`
  - Contractors: `app.contractor_assignments` -> `app.field_contacts` + `app.work_orders`

Mandatory invariants:
  - Never trusts caller-supplied emails, phones, names, or opt-in flags.
  - Never falls back to demo department emails (`app.departments.is_real_contact = false`).
  - Never routes automated voice calls to citizens.
  - Redacts complaint text and locality details for sensitive or identity-hidden cases.
"""

from __future__ import annotations

import uuid
from dataclasses import dataclass
from datetime import UTC, datetime
from typing import Any, Literal, Protocol

import psycopg

from app.core.config import Settings
from app.core.database import open_backend_service_transaction
from app.features.communications.schemas import CommunicationChannel
from app.features.communications.security import is_within_contact_hours, normalize_e164_phone

AudienceType = Literal["citizen", "officer", "field_delegate", "contractor", "escalation_admin"]

SkipReasonCode = Literal[
    "SKIPPED_NOT_FOUND",
    "SKIPPED_STALE_ASSIGNMENT",
    "SKIPPED_ALREADY_DECIDED",
    "BLOCKED_UNVERIFIED_CONTACT",
    "BLOCKED_OPT_OUT",
    "BLOCKED_CONSENT_MISSING",
    "BLOCKED_CONSENT_REVOKED",
    "BLOCKED_SUPPRESSED",
    "BLOCKED_DEMO_DEPARTMENT",
    "BLOCKED_UNAVAILABLE_RECIPIENT",
    "OUTSIDE_CONTACT_HOURS",
    "CITIZEN_VOICE_FORBIDDEN",
    "BLOCKED_RESOLVER_UNCONFIGURED",
]


@dataclass(frozen=True)
class ContactSnapshot:
    """Minimal contact record returned from app.resolve_notification_contact(uuid)."""

    user_id: uuid.UUID
    display_name: str
    email: str | None
    email_verified: bool
    phone_e164: str | None
    phone_verified: bool
    whatsapp_e164: str | None
    whatsapp_verified: bool
    whatsapp_opt_in: bool
    whatsapp_opted_out_at: datetime | None
    preferred_language: Literal["en", "hi", "mr"]
    milestone_events_enabled: bool
    verification_requests_enabled: bool
    email_suppressed: bool


@dataclass(frozen=True)
class ResolvedDispatchDecision:
    """Authoritative yes/no decision + minimal privacy-scoped payload for n8n."""

    allowed: bool
    audience: AudienceType
    channel: CommunicationChannel
    skip_reason: SkipReasonCode | None = None
    detail: str | None = None
    recipient_id: str | None = None
    recipient_name: str | None = None
    recipient_email: str | None = None
    recipient_phone_e164: str | None = None
    language: Literal["en", "hi", "mr"] = "en"
    grievance_id: str | None = None
    tracking_ref: str | None = None
    status: str | None = None
    updated_at: datetime | None = None
    assignment_id: str | None = None
    work_order_number: str | None = None
    is_sensitive: bool = False
    identity_hiding: bool = False
    safe_subject: str | None = None
    safe_summary: str | None = None
    department_name: str | None = None
    location_text: str | None = None
    map_url: str | None = None
    required_action: str | None = None
    visit_window: str | None = None
    deadline_at: datetime | None = None


class RecipientResolverPort(Protocol):
    def resolve_citizen(
        self,
        *,
        grievance_id: uuid.UUID,
        channel: CommunicationChannel,
        event_kind: str = "milestone",
        at_time: datetime | None = None,
    ) -> ResolvedDispatchDecision: ...

    def resolve_officer(
        self,
        *,
        grievance_id: uuid.UUID,
        channel: CommunicationChannel,
        escalate_if_missing: bool = False,
        at_time: datetime | None = None,
    ) -> ResolvedDispatchDecision: ...

    def resolve_field_delegate(
        self,
        *,
        delegation_id: uuid.UUID,
        channel: CommunicationChannel,
        at_time: datetime | None = None,
    ) -> ResolvedDispatchDecision: ...

    def resolve_contractor(
        self,
        *,
        contractor_assignment_id: uuid.UUID,
        channel: CommunicationChannel,
        at_time: datetime | None = None,
    ) -> ResolvedDispatchDecision: ...


def mask_contact_value(value: str | None) -> str:
    """Mask email or phone for immutable audit logs without storing raw PII."""
    if not value:
        return "[none]"
    clean = value.strip()
    if "@" in clean:
        local, domain = clean.split("@", 1)
        head = local[:2] if len(local) >= 2 else local[:1]
        return f"{head}***@{domain}"
    if len(clean) >= 4:
        return f"***{clean[-4:]}"
    return "***"


def _safe_lang(raw: str | None) -> Literal["en", "hi", "mr"]:
    return raw if raw in ("en", "hi", "mr") else "en"  # type: ignore[return-value]


def _generic_sensitive_summary(tracking_ref: str, lang: Literal["en", "hi", "mr"]) -> str:
    if lang == "hi":
        return f"प्रकरण {tracking_ref} में नया अपडेट है। कृपया सुरक्षित पोर्टल पर लॉगिन करके देखें।"
    if lang == "mr":
        return f"प्रकरण {tracking_ref} मध्ये नवीन अपडेट आहे. कृपया सुरक्षित पोर्टलवर लॉगिन करून पहा."
    return (
        f"There is an update on case {tracking_ref}. "
        "Please sign in to the secure LokSuno portal to view details."
    )


def _check_contact_channel(
    contact: ContactSnapshot,
    *,
    audience: AudienceType,
    channel: CommunicationChannel,
    event_kind: str,
    settings: Settings,
    at_time: datetime | None,
) -> tuple[bool, SkipReasonCode | None, str | None, str | None, str | None]:
    """Validate channel eligibility strictly from DB verification & consent state."""
    if channel == "voice_call":
        if audience == "citizen":
            return (
                False,
                "CITIZEN_VOICE_FORBIDDEN",
                "Automated voice calls to citizens are forbidden.",
                None,
                None,
            )
        if not is_within_contact_hours(settings, at_time=at_time):
            return (
                False,
                "OUTSIDE_CONTACT_HOURS",
                "Outside permitted local calling window.",
                None,
                None,
            )
        phone = normalize_e164_phone(contact.phone_e164)
        if not contact.phone_verified or not phone:
            return (
                False,
                "BLOCKED_UNVERIFIED_CONTACT",
                "Verified E.164 phone number required.",
                None,
                None,
            )
        return True, None, None, None, phone

    if channel == "email":
        if not contact.email:
            return False, "BLOCKED_UNVERIFIED_CONTACT", "Recipient email is missing.", None, None
        if contact.email_suppressed:
            return (
                False,
                "BLOCKED_SUPPRESSED",
                "Recipient email is on suppression list.",
                None,
                None,
            )
        if not contact.email_verified and event_kind != "verification":
            return (
                False,
                "BLOCKED_UNVERIFIED_CONTACT",
                "Recipient email is not verified.",
                None,
                None,
            )
        return True, None, None, contact.email, None

    if channel == "whatsapp":
        if not is_within_contact_hours(settings, at_time=at_time) and audience != "citizen":
            return (
                False,
                "OUTSIDE_CONTACT_HOURS",
                "Outside permitted local contact window.",
                None,
                None,
            )
        wa_phone = normalize_e164_phone(contact.whatsapp_e164)
        if not contact.whatsapp_verified or not wa_phone:
            return (
                False,
                "BLOCKED_UNVERIFIED_CONTACT",
                "Verified WhatsApp E.164 number required.",
                None,
                None,
            )
        if not contact.whatsapp_opt_in or contact.whatsapp_opted_out_at is not None:
            return (
                False,
                "BLOCKED_OPT_OUT",
                "Recipient has not opted in (or opted out) of WhatsApp.",
                None,
                None,
            )
        if (
            audience == "citizen"
            and event_kind == "milestone"
            and not contact.milestone_events_enabled
        ):
            return False, "BLOCKED_OPT_OUT", "Citizen disabled milestone notifications.", None, None
        if (
            audience == "citizen"
            and event_kind == "verification"
            and not contact.verification_requests_enabled
        ):
            return (
                False,
                "BLOCKED_OPT_OUT",
                "Citizen disabled verification notifications.",
                None,
                None,
            )
        return True, None, None, None, wa_phone

    return True, None, None, contact.email, contact.phone_e164


def check_notification_consent_status(
    consent_status: str | None,
    *,
    event_kind: str,
) -> tuple[bool, SkipReasonCode | None, str | None]:
    """Fail-closed consent gate for optional citizen communications.

    Verification messages (`event_kind == 'verification'`) bypass optional
    `NOTIFICATION_UPDATES` consent so users can complete email/phone verification.
    """
    if event_kind == "verification":
        return True, None, None
    if consent_status is None:
        return (
            False,
            "BLOCKED_CONSENT_MISSING",
            "Missing GRANTED NOTIFICATION_UPDATES consent record (fail-closed).",
        )
    normalized = consent_status.strip().upper()
    if normalized == "REVOKED":
        return (
            False,
            "BLOCKED_CONSENT_REVOKED",
            "Citizen revoked NOTIFICATION_UPDATES consent.",
        )
    if normalized != "GRANTED":
        return (
            False,
            "BLOCKED_CONSENT_MISSING",
            f"Unexpected NOTIFICATION_UPDATES consent status '{normalized}' (fail-closed).",
        )
    return True, None, None


class PostgresRecipientResolver:
    """Production resolver reading strictly from live PostgreSQL via loksuno_service_worker."""

    def __init__(self, settings: Settings) -> None:
        self._settings = settings

    @staticmethod
    def _fetch_contact(conn: psycopg.Connection[Any], user_id: uuid.UUID) -> ContactSnapshot | None:
        row = conn.execute(
            """
            SELECT user_id, display_name, email, email_verified,
                   phone_e164, phone_verified, whatsapp_e164, whatsapp_verified,
                   whatsapp_opt_in, whatsapp_opted_out_at, preferred_language,
                   milestone_events_enabled, verification_requests_enabled, email_suppressed
            FROM app.resolve_notification_contact(%s)
            """,
            (user_id,),
        ).fetchone()
        if row is None:
            return None
        return ContactSnapshot(
            user_id=row[0],
            display_name=str(row[1]),
            email=str(row[2]) if row[2] else None,
            email_verified=bool(row[3]),
            phone_e164=str(row[4]) if row[4] else None,
            phone_verified=bool(row[5]),
            whatsapp_e164=str(row[6]) if row[6] else None,
            whatsapp_verified=bool(row[7]),
            whatsapp_opt_in=bool(row[8]),
            whatsapp_opted_out_at=row[9],
            preferred_language=_safe_lang(str(row[10]) if row[10] else "en"),
            milestone_events_enabled=bool(row[11]),
            verification_requests_enabled=bool(row[12]),
            email_suppressed=bool(row[13]),
        )

    def resolve_citizen(
        self,
        *,
        grievance_id: uuid.UUID,
        channel: CommunicationChannel,
        event_kind: str = "milestone",
        at_time: datetime | None = None,
    ) -> ResolvedDispatchDecision:
        if channel == "voice_call":
            return ResolvedDispatchDecision(
                allowed=False,
                audience="citizen",
                channel=channel,
                skip_reason="CITIZEN_VOICE_FORBIDDEN",
                detail="Automated voice calls to citizens are strictly forbidden.",
                grievance_id=str(grievance_id),
            )
        with open_backend_service_transaction(self._settings) as conn:
            row = conn.execute(
                """
                SELECT g.id, g.tracking_ref, g.citizen_user_id, g.is_sensitive,
                       g.identity_hiding, g.public_summary, g.preferred_language,
                       d.department_name, g.sla_due_at, g.status, g.updated_at
                FROM app.grievances g
                JOIN app.departments d ON d.id = g.department_id
                WHERE g.id = %s
                """,
                (grievance_id,),
            ).fetchone()
            if row is None:
                return ResolvedDispatchDecision(
                    allowed=False,
                    audience="citizen",
                    channel=channel,
                    skip_reason="SKIPPED_NOT_FOUND",
                    detail="Grievance record not found.",
                    grievance_id=str(grievance_id),
                )
            (
                gid,
                ref,
                citizen_uid,
                is_sens,
                hide_id,
                summary,
                g_lang,
                dept_name,
                sla_due,
                g_status,
                g_updated_at,
            ) = row
            if event_kind != "verification":
                consent_row = conn.execute(
                    """
                    SELECT status
                    FROM app.consent_records
                    WHERE actor_user_id = %s
                      AND purpose = 'NOTIFICATION_UPDATES'
                      AND (grievance_id IS NULL OR grievance_id = %s)
                    ORDER BY
                        CASE WHEN grievance_id = %s THEN 0 ELSE 1 END,
                        created_at DESC,
                        granted_at DESC
                    LIMIT 1
                    """,
                    (citizen_uid, gid, gid),
                ).fetchone()
                c_ok, c_reason, c_detail = check_notification_consent_status(
                    str(consent_row[0]) if consent_row and consent_row[0] else None,
                    event_kind=event_kind,
                )
                if not c_ok:
                    return ResolvedDispatchDecision(
                        allowed=False,
                        audience="citizen",
                        channel=channel,
                        skip_reason=c_reason,
                        detail=c_detail,
                        recipient_id=str(citizen_uid),
                        grievance_id=str(gid),
                        tracking_ref=str(ref),
                        is_sensitive=bool(is_sens),
                        identity_hiding=bool(hide_id),
                        department_name=str(dept_name),
                    )
            contact = self._fetch_contact(conn, citizen_uid)
            if contact is None:
                return ResolvedDispatchDecision(
                    allowed=False,
                    audience="citizen",
                    channel=channel,
                    skip_reason="BLOCKED_UNVERIFIED_CONTACT",
                    detail="Citizen account not found, deleted, or suspended.",
                    grievance_id=str(gid),
                    tracking_ref=str(ref),
                )
            ok, reason, detail, email, phone = _check_contact_channel(
                contact,
                audience="citizen",
                channel=channel,
                event_kind=event_kind,
                settings=self._settings,
                at_time=at_time,
            )
            lang = contact.preferred_language or _safe_lang(str(g_lang))
            safe_msg = (
                _generic_sensitive_summary(str(ref), lang)
                if (is_sens or hide_id)
                else str(summary or f"Update on case {ref}.")[:400]
            )
            return ResolvedDispatchDecision(
                allowed=ok,
                audience="citizen",
                channel=channel,
                skip_reason=reason,
                detail=detail,
                recipient_id=str(contact.user_id),
                recipient_name=contact.display_name,
                recipient_email=email,
                recipient_phone_e164=phone,
                language=lang,
                grievance_id=str(gid),
                tracking_ref=str(ref),
                status=str(g_status) if g_status else None,
                updated_at=g_updated_at if isinstance(g_updated_at, datetime) else None,
                is_sensitive=bool(is_sens),
                identity_hiding=bool(hide_id),
                safe_subject=f"LokSuno Update – Grievance {ref}",
                safe_summary=safe_msg,
                department_name=str(dept_name),
                deadline_at=sla_due,
            )

    def resolve_officer(
        self,
        *,
        grievance_id: uuid.UUID,
        channel: CommunicationChannel,
        escalate_if_missing: bool = False,
        at_time: datetime | None = None,
    ) -> ResolvedDispatchDecision:
        with open_backend_service_transaction(self._settings) as conn:
            g_row = conn.execute(
                """
                SELECT g.id, g.tracking_ref, g.department_id, g.jurisdiction_id,
                       g.assigned_officer_id, g.is_sensitive, g.identity_hiding,
                       g.sla_due_at, d.department_name, d.is_real_contact
                FROM app.grievances g
                JOIN app.departments d ON d.id = g.department_id
                WHERE g.id = %s
                """,
                (grievance_id,),
            ).fetchone()
            if g_row is None:
                return ResolvedDispatchDecision(
                    allowed=False,
                    audience="officer",
                    channel=channel,
                    skip_reason="SKIPPED_NOT_FOUND",
                    detail="Grievance record not found.",
                    grievance_id=str(grievance_id),
                )
            gid, ref, dept_id, juris_id, officer_id, is_sens, hide_id, sla_due, dept_name, _real = (
                g_row
            )

            target_uid: uuid.UUID | None = None
            audience: AudienceType = "officer"
            if officer_id is not None:
                valid_staff = conn.execute(
                    """
                    SELECT sa.user_id
                    FROM app.staff_assignments sa
                    WHERE sa.user_id = %s
                      AND sa.department_id = %s
                      AND (sa.jurisdiction_id IS NULL OR sa.jurisdiction_id = %s)
                      AND sa.is_active = true
                      AND (sa.expires_at IS NULL OR sa.expires_at > now())
                      AND sa.availability_status = 'AVAILABLE'
                    LIMIT 1
                    """,
                    (officer_id, dept_id, juris_id),
                ).fetchone()
                if valid_staff is not None:
                    target_uid = valid_staff[0]

            if target_uid is None and escalate_if_missing:
                # Prefer supervisor if live CHECK allows it, else dept admin, else platform admin.
                esc_row = conn.execute(
                    """
                    SELECT sa.user_id
                    FROM app.staff_assignments sa
                    WHERE sa.department_id = %s
                      AND sa.is_active = true
                      AND (sa.expires_at IS NULL OR sa.expires_at > now())
                      AND sa.availability_status = 'AVAILABLE'
                      AND sa.role IN ('supervisor', 'admin')
                    ORDER BY CASE sa.role WHEN 'supervisor' THEN 1 ELSE 2 END, sa.updated_at DESC
                    LIMIT 1
                    """,
                    (dept_id,),
                ).fetchone()
                if esc_row is not None:
                    target_uid = esc_row[0]
                    audience = "escalation_admin"
                else:
                    pa_row = conn.execute(
                        """
                        SELECT user_id FROM app.platform_admins
                        WHERE is_active = true
                        ORDER BY created_at ASC
                        LIMIT 1
                        """
                    ).fetchone()
                    if pa_row is not None:
                        target_uid = pa_row[0]
                        audience = "escalation_admin"

            if target_uid is None:
                return ResolvedDispatchDecision(
                    allowed=False,
                    audience="officer",
                    channel=channel,
                    skip_reason="SKIPPED_STALE_ASSIGNMENT",
                    detail=(
                        "No active, non-expired, available officer/admin found for this "
                        "department and jurisdiction. Demo department emails are never used."
                    ),
                    grievance_id=str(gid),
                    tracking_ref=str(ref),
                    department_name=str(dept_name),
                )

            contact = self._fetch_contact(conn, target_uid)
            if contact is None:
                return ResolvedDispatchDecision(
                    allowed=False,
                    audience=audience,
                    channel=channel,
                    skip_reason="BLOCKED_UNVERIFIED_CONTACT",
                    detail="Assigned staff auth profile is unavailable.",
                    grievance_id=str(gid),
                    tracking_ref=str(ref),
                )
            ok, reason, detail, email, phone = _check_contact_channel(
                contact,
                audience=audience,
                channel=channel,
                event_kind="operational",
                settings=self._settings,
                at_time=at_time,
            )
            return ResolvedDispatchDecision(
                allowed=ok,
                audience=audience,
                channel=channel,
                skip_reason=reason,
                detail=detail,
                recipient_id=str(contact.user_id),
                recipient_name=contact.display_name,
                recipient_email=email,
                recipient_phone_e164=phone,
                language=contact.preferred_language,
                grievance_id=str(gid),
                tracking_ref=str(ref),
                is_sensitive=bool(is_sens),
                identity_hiding=bool(hide_id),
                safe_subject=f"Action Required — {ref}",
                safe_summary=(
                    _generic_sensitive_summary(str(ref), contact.preferred_language)
                    if (is_sens or hide_id)
                    else f"Operational update for grievance {ref} ({dept_name})."
                ),
                department_name=str(dept_name),
                deadline_at=sla_due,
            )

    def resolve_field_delegate(
        self,
        *,
        delegation_id: uuid.UUID,
        channel: CommunicationChannel,
        at_time: datetime | None = None,
    ) -> ResolvedDispatchDecision:
        with open_backend_service_transaction(self._settings) as conn:
            row = conn.execute(
                """
                SELECT fd.id, fd.grievance_id, fd.target_officer_id, fd.delegation_scope,
                       fd.status, fd.sla_due_at_snapshot, g.tracking_ref, g.department_id,
                       g.is_sensitive, g.identity_hiding, d.department_name
                FROM app.field_delegations fd
                JOIN app.grievances g ON g.id = fd.grievance_id
                JOIN app.departments d ON d.id = g.department_id
                WHERE fd.id = %s
                """,
                (delegation_id,),
            ).fetchone()
            if row is None:
                return ResolvedDispatchDecision(
                    allowed=False,
                    audience="field_delegate",
                    channel=channel,
                    skip_reason="SKIPPED_NOT_FOUND",
                    detail="Field delegation record not found.",
                )
            (
                did,
                gid,
                target_uid,
                scope,
                d_status,
                sla_snap,
                ref,
                dept_id,
                is_sens,
                hide_id,
                dept_name,
            ) = row
            if str(d_status) != "DELEGATED":
                return ResolvedDispatchDecision(
                    allowed=False,
                    audience="field_delegate",
                    channel=channel,
                    skip_reason="SKIPPED_STALE_ASSIGNMENT",
                    detail=f"Delegation status is {d_status}, not DELEGATED.",
                    grievance_id=str(gid),
                    tracking_ref=str(ref),
                )
            valid = conn.execute(
                """
                SELECT 1 FROM app.staff_assignments sa
                WHERE sa.user_id = %s
                  AND sa.department_id = %s
                  AND sa.is_active = true
                  AND (sa.expires_at IS NULL OR sa.expires_at > now())
                  AND sa.availability_status = 'AVAILABLE'
                LIMIT 1
                """,
                (target_uid, dept_id),
            ).fetchone()
            if valid is None:
                return ResolvedDispatchDecision(
                    allowed=False,
                    audience="field_delegate",
                    channel=channel,
                    skip_reason="BLOCKED_UNAVAILABLE_RECIPIENT",
                    detail="Delegated field officer is inactive, expired, or unavailable.",
                    grievance_id=str(gid),
                    tracking_ref=str(ref),
                )
            contact = self._fetch_contact(conn, target_uid)
            if contact is None:
                return ResolvedDispatchDecision(
                    allowed=False,
                    audience="field_delegate",
                    channel=channel,
                    skip_reason="BLOCKED_UNVERIFIED_CONTACT",
                    detail="Field delegate profile unavailable.",
                    grievance_id=str(gid),
                    tracking_ref=str(ref),
                )
            ok, reason, detail, email, phone = _check_contact_channel(
                contact,
                audience="field_delegate",
                channel=channel,
                event_kind="operational",
                settings=self._settings,
                at_time=at_time,
            )
            return ResolvedDispatchDecision(
                allowed=ok,
                audience="field_delegate",
                channel=channel,
                skip_reason=reason,
                detail=detail,
                recipient_id=str(contact.user_id),
                recipient_name=contact.display_name,
                recipient_email=email,
                recipient_phone_e164=phone,
                language=contact.preferred_language,
                grievance_id=str(gid),
                tracking_ref=str(ref),
                assignment_id=str(did),
                is_sensitive=bool(is_sens),
                identity_hiding=bool(hide_id),
                safe_subject=f"Field Task Delegated — {ref}",
                safe_summary=(
                    _generic_sensitive_summary(str(ref), contact.preferred_language)
                    if (is_sens or hide_id)
                    else f"Field scope {scope} delegated for grievance {ref} ({dept_name})."
                ),
                department_name=str(dept_name),
                deadline_at=sla_snap,
            )

    def resolve_contractor(
        self,
        *,
        contractor_assignment_id: uuid.UUID,
        channel: CommunicationChannel,
        at_time: datetime | None = None,
    ) -> ResolvedDispatchDecision:
        with open_backend_service_transaction(self._settings) as conn:
            row = conn.execute(
                """
                SELECT ca.id, ca.grievance_id, ca.department_id, ca.assignment_status,
                       ca.work_instructions, ca.visit_date, ca.visit_window_start,
                       ca.visit_window_end, ca.resolution_deadline,
                       fc.id, fc.full_name, fc.email, fc.email_valid,
                       fc.whatsapp_phone, fc.whatsapp_phone_valid,
                       fc.whatsapp_opt_in_status, fc.is_active, fc.availability_status,
                       g.tracking_ref, g.is_sensitive, g.identity_hiding,
                       d.department_name, wo.work_order_number, g.status, g.updated_at,
                       COALESCE(
                           NULLIF(CONCAT_WS(', ', g.broad_locality, g.broad_taluka), ''),
                           'Not specified'
                       )
                FROM app.contractor_assignments ca
                JOIN app.field_contacts fc ON fc.id = ca.contractor_contact_id
                JOIN app.grievances g ON g.id = ca.grievance_id
                JOIN app.departments d ON d.id = ca.department_id
                LEFT JOIN app.work_orders wo ON wo.contractor_assignment_id = ca.id
                WHERE ca.id = %s
                LIMIT 1
                """,
                (contractor_assignment_id,),
            ).fetchone()
            if row is None:
                return ResolvedDispatchDecision(
                    allowed=False,
                    audience="contractor",
                    channel=channel,
                    skip_reason="SKIPPED_NOT_FOUND",
                    detail="Contractor assignment record not found.",
                    assignment_id=str(contractor_assignment_id),
                )
            (
                ca_id,
                gid,
                _dept_id,
                a_status,
                instructions,
                v_date,
                v_start,
                v_end,
                res_due,
                fc_id,
                fc_name,
                fc_email,
                fc_email_ok,
                fc_wa,
                fc_wa_ok,
                fc_opt_in,
                fc_active,
                fc_avail,
                ref,
                is_sens,
                hide_id,
                dept_name,
                wo_num,
                g_status,
                g_updated_at,
                g_loc_label,
            ) = row
            if str(a_status) != "PENDING_CONFIRMATION":
                return ResolvedDispatchDecision(
                    allowed=False,
                    audience="contractor",
                    channel=channel,
                    skip_reason="SKIPPED_ALREADY_DECIDED",
                    detail=f"Contractor assignment already {a_status}; outreach stopped.",
                    assignment_id=str(ca_id),
                    grievance_id=str(gid),
                    tracking_ref=str(ref),
                    work_order_number=str(wo_num) if wo_num else None,
                )
            if not fc_active or str(fc_avail) != "AVAILABLE":
                return ResolvedDispatchDecision(
                    allowed=False,
                    audience="contractor",
                    channel=channel,
                    skip_reason="BLOCKED_UNAVAILABLE_RECIPIENT",
                    detail=f"Contractor contact inactive or availability={fc_avail}.",
                    assignment_id=str(ca_id),
                    grievance_id=str(gid),
                    tracking_ref=str(ref),
                )

            email: str | None = None
            phone: str | None = None
            if channel == "email":
                if not fc_email or not fc_email_ok:
                    return ResolvedDispatchDecision(
                        allowed=False,
                        audience="contractor",
                        channel=channel,
                        skip_reason="BLOCKED_UNVERIFIED_CONTACT",
                        detail="Contractor email missing or unvalidated.",
                        assignment_id=str(ca_id),
                        grievance_id=str(gid),
                    )
                suppressed = conn.execute(
                    "SELECT 1 FROM app.notification_suppressions WHERE lower(email) = lower(%s)",
                    (fc_email,),
                ).fetchone()
                if suppressed:
                    return ResolvedDispatchDecision(
                        allowed=False,
                        audience="contractor",
                        channel=channel,
                        skip_reason="BLOCKED_SUPPRESSED",
                        detail="Contractor email is suppressed.",
                        assignment_id=str(ca_id),
                        grievance_id=str(gid),
                    )
                email = str(fc_email).strip().lower()
            elif channel == "whatsapp":
                if not is_within_contact_hours(self._settings, at_time=at_time):
                    return ResolvedDispatchDecision(
                        allowed=False,
                        audience="contractor",
                        channel=channel,
                        skip_reason="OUTSIDE_CONTACT_HOURS",
                        detail="Outside permitted local WhatsApp outreach window.",
                        assignment_id=str(ca_id),
                        grievance_id=str(gid),
                    )
                if str(fc_opt_in) != "opted_in":
                    return ResolvedDispatchDecision(
                        allowed=False,
                        audience="contractor",
                        channel=channel,
                        skip_reason="BLOCKED_OPT_OUT",
                        detail=f"Contractor WhatsApp opt-in status is '{fc_opt_in}'.",
                        assignment_id=str(ca_id),
                        grievance_id=str(gid),
                    )
                phone = normalize_e164_phone(str(fc_wa) if fc_wa else None)
                if not fc_wa_ok or not phone:
                    return ResolvedDispatchDecision(
                        allowed=False,
                        audience="contractor",
                        channel=channel,
                        skip_reason="BLOCKED_UNVERIFIED_CONTACT",
                        detail="Contractor WhatsApp number invalid or missing.",
                        assignment_id=str(ca_id),
                        grievance_id=str(gid),
                    )
            elif channel == "voice_call":
                if not is_within_contact_hours(self._settings, at_time=at_time):
                    return ResolvedDispatchDecision(
                        allowed=False,
                        audience="contractor",
                        channel=channel,
                        skip_reason="OUTSIDE_CONTACT_HOURS",
                        detail="Outside permitted local AI voice calling window.",
                        assignment_id=str(ca_id),
                        grievance_id=str(gid),
                    )
                phone = normalize_e164_phone(str(fc_wa) if fc_wa else None)
                if not phone:
                    return ResolvedDispatchDecision(
                        allowed=False,
                        audience="contractor",
                        channel=channel,
                        skip_reason="BLOCKED_UNVERIFIED_CONTACT",
                        detail="Contractor phone number invalid or missing for voice call.",
                        assignment_id=str(ca_id),
                        grievance_id=str(gid),
                    )

            visit_window = f"{v_date} {v_start}-{v_end}" if v_date else None
            map_url: str | None = None
            if not (is_sens or hide_id):
                from app.features.contractor_automation.safety_helpers import build_google_maps_url
                from app.features.contractor_automation.service import _lookup_grievance_coords

                c_lat, c_lon, sens_flag = _lookup_grievance_coords(conn, gid)
                if not sens_flag:
                    map_url = build_google_maps_url(c_lat, c_lon)
            loc_text = (
                "Restricted (view inside contractor portal)"
                if (is_sens or hide_id)
                else str(g_loc_label or "Not specified")
            )
            req_action = (
                "Confirm assignment (ACCEPT / DECLINE / CLARIFY) within 2 hours and "
                "upload BEFORE/AFTER completion photos (150 m EXIF GPS verification)."
            )
            safe_summary = (
                f"Work order {wo_num or ca_id} assigned for case {ref}."
                if (is_sens or hide_id)
                else str(instructions or f"Work assignment for case {ref}.")[:500]
            )
            return ResolvedDispatchDecision(
                allowed=True,
                audience="contractor",
                channel=channel,
                recipient_id=str(fc_id),
                recipient_name=str(fc_name or "Contractor"),
                recipient_email=email,
                recipient_phone_e164=phone,
                language="en",
                grievance_id=str(gid),
                tracking_ref=str(ref),
                status=str(g_status) if g_status else None,
                updated_at=g_updated_at if isinstance(g_updated_at, datetime) else None,
                assignment_id=str(ca_id),
                work_order_number=str(wo_num) if wo_num else None,
                is_sensitive=bool(is_sens),
                identity_hiding=bool(hide_id),
                safe_subject=f"LokSuno Work Assignment – {wo_num or ref}",
                safe_summary=safe_summary,
                department_name=str(dept_name),
                location_text=loc_text,
                map_url=map_url,
                required_action=req_action,
                visit_window=visit_window,
                deadline_at=res_due if isinstance(res_due, datetime) else datetime.now(UTC),
            )
