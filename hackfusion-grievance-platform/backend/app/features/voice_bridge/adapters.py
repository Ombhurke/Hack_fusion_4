"""Stage 7 real service adapters connecting `loksuno-voice` contracts to LokSuno core services.

Zero fixture data in production: each adapter delegates to the actual LokSuno backend services
(`grievance_intake_service`, `citizen_service`, `v4_workspace/lifecycle_service`, and
`WhatsAppCoordinationService`) via clean dependency-injectable callables for offline testing.
"""

from __future__ import annotations

import re
import uuid
from typing import Any, Protocol

from fastapi import HTTPException, status

from app.core.auth import AuthenticatedCitizen
from app.core.config import Settings
from app.features.voice_bridge.contracts import NANDED_TALUKAS
from app.features.whatsapp.schemas import ChannelPreference
from app.features.whatsapp.service import (
    WhatsAppBudgetState,
    check_budget_and_rate_limits,
    is_recipient_allowlisted,
    select_dispatch_channels,
)
from app.schemas.citizen import CreateGrievanceRequest
from app.services import citizen_service, grievance_intake_service

_NANDED_MAP = {t.lower(): t for t in NANDED_TALUKAS}


def normalize_nanded_taluka(raw: str | None) -> str | None:
    if not raw or not isinstance(raw, str):
        return None
    cleaned = re.sub(r"\s+", " ", raw.strip()).lower()
    if cleaned.endswith(" taluka"):
        cleaned = cleaned[:-7].strip()
    if cleaned.endswith(" urban") and cleaned[:-6].strip() in _NANDED_MAP:
        cleaned = cleaned[:-6].strip()
    return _NANDED_MAP.get(cleaned)


class CoreCaseReader(Protocol):
    """Read-only lookup for an authorized canonical grievance snapshot."""

    def get_case_snapshot(self, case_ref: str) -> dict[str, Any] | None: ...


class PostgresCoreCaseReader:
    """Real authorized CoreCaseReader reading canonical LokSuno PostgreSQL tables.

    Reads:
    - app.grievances (id, tracking_ref, citizen_user_id, department_id, status, is_sensitive,
      identity_hiding, title, public_summary, sla_due_at, version, preferred_language)
    - app.departments (source_department_id, department_name)
    - app.v4_consultation_cycles (active cycle_id, citizen_due_at)
    - app.v4_consultation_replies (whether already answered)
    - app.citizen_notification_preferences (opt-in/opt-out check via savepoint; fails closed)
    """

    def __init__(self, settings: Settings) -> None:
        self._settings = settings

    def get_case_snapshot(self, case_ref: str) -> dict[str, Any] | None:
        from app.core.database import open_backend_service_transaction

        ref = (case_ref or "").strip()
        if not ref:
            return None
        with open_backend_service_transaction(self._settings) as conn:
            row = conn.execute(
                """
                SELECT
                    g.id::text,
                    g.tracking_ref,
                    g.citizen_user_id::text,
                    g.department_id::text,
                    d.source_department_id,
                    d.department_name,
                    g.status,
                    g.is_sensitive,
                    g.identity_hiding,
                    g.title,
                    g.public_summary,
                    g.sla_due_at,
                    g.version,
                    g.preferred_language
                FROM app.grievances g
                JOIN app.departments d ON d.id = g.department_id
                WHERE g.tracking_ref = %s
                LIMIT 1;
                """,
                (ref,),
            ).fetchone()
            if row is None:
                return None

            grievance_id = str(row[0])
            citizen_user_id = str(row[2])
            cycle_id: str | None = None
            deadline_epoch: int | None = int(row[11].timestamp()) if row[11] else None
            already_answered = False

            try:
                conn.execute("SAVEPOINT voice_cyc_sp;")
                cyc = conn.execute(
                    """
                    SELECT cycle_id, citizen_due_at
                    FROM app.v4_consultation_cycles
                    WHERE grievance_id = %s::uuid
                      AND status = 'ACTIVE'
                    ORDER BY created_at DESC
                    LIMIT 1;
                    """,
                    (grievance_id,),
                ).fetchone()
                if cyc is not None:
                    cycle_id = str(cyc[0])
                    if cyc[1] is not None:
                        deadline_epoch = int(cyc[1].timestamp())
                    rep = conn.execute(
                        "SELECT 1 FROM app.v4_consultation_replies WHERE cycle_id = %s LIMIT 1;",
                        (cycle_id,),
                    ).fetchone()
                    already_answered = rep is not None
                conn.execute("RELEASE SAVEPOINT voice_cyc_sp;")
            except Exception:
                conn.execute("ROLLBACK TO SAVEPOINT voice_cyc_sp;")

            # Explicit voice consent ONLY from app.consent_records (never inferred from WhatsApp or caller ID).
            voice_consent_active = False
            voice_opted_out = False
            try:
                conn.execute("SAVEPOINT voice_consent_sp;")
                c_row = conn.execute(
                    """
                    SELECT status
                    FROM app.consent_records
                    WHERE actor_user_id = %s::uuid
                      AND purpose IN ('VOICE_OUTBOUND_CALL', 'VOICE_BROWSER_SESSION')
                      AND (grievance_id IS NULL OR grievance_id = %s::uuid)
                    ORDER BY granted_at DESC
                    LIMIT 1;
                    """,
                    (citizen_user_id, grievance_id),
                ).fetchone()
                if c_row is not None:
                    st_val = str(c_row[0] or "").upper()
                    voice_consent_active = st_val == "GRANTED"
                    voice_opted_out = st_val == "REVOKED"
                conn.execute("RELEASE SAVEPOINT voice_consent_sp;")
            except Exception:
                conn.execute("ROLLBACK TO SAVEPOINT voice_consent_sp;")
                voice_consent_active = False

            attachments_count = 0
            broad_locality = ""
            try:
                conn.execute("SAVEPOINT voice_meta_sp;")
                m_row = conn.execute(
                    """
                    SELECT g.broad_locality,
                           (SELECT count(*)::int FROM app.grievance_attachments ga WHERE ga.grievance_id = g.id)
                    FROM app.grievances g
                    WHERE g.id = %s::uuid
                    """,
                    (grievance_id,),
                ).fetchone()
                if m_row is not None:
                    broad_locality = str(m_row[0] or "")
                    attachments_count = int(m_row[1] or 0)
                conn.execute("RELEASE SAVEPOINT voice_meta_sp;")
            except Exception:
                conn.execute("ROLLBACK TO SAVEPOINT voice_meta_sp;")

            missing_fields: list[str] = []
            if not (row[10] or "").strip():
                missing_fields.append("problem_details")
            if row[6] == "NEEDS_CLARIFICATION":
                missing_fields.append("citizen_clarification")
            if not broad_locality.strip():
                missing_fields.append("exact_location")

            return {
                "grievance_id": grievance_id,
                "case_ref": str(row[1]),
                "owner_user_id": citizen_user_id,
                "department_id": str(row[4] or row[3]),
                "department_uuid": str(row[3]),
                "department_name": str(row[5] or ""),
                "status": str(row[6]),
                "sensitive": bool(row[7]),
                "identity_hiding": bool(row[8]),
                "summary": f"{row[9] or ''} {row[10] or ''}".strip(),
                "broad_locality": broad_locality,
                "attachments_count": attachments_count,
                "deadline_epoch": deadline_epoch,
                "version": int(row[12]),
                "preferred_language": str(row[13] or "en"),
                "cycle_id": cycle_id,
                "verification_answered": already_answered,
                "voice_consent_active": voice_consent_active,
                "voice_opted_out": voice_opted_out,
                "missing_fields": missing_fields,
            }


class EmployeeReviewSink(Protocol):
    """Persists confirmed voice results into the real V4 independent review workflow."""

    def enqueue_review_entry(
        self,
        *,
        packet_id: str,
        case_ref: str,
        grievance_id: str | None,
        epoch: int,
        kind: str,
        payload: dict[str, Any],
    ) -> dict[str, Any]: ...


class PostgresEmployeeReviewSink:
    """Writes idempotent review packets into canonical `app.v4_independent_review_entries`."""

    def __init__(self, settings: Settings) -> None:
        self._settings = settings

    def enqueue_review_entry(
        self,
        *,
        packet_id: str,
        case_ref: str,
        grievance_id: str | None,
        epoch: int,
        kind: str,
        payload: dict[str, Any],
    ) -> dict[str, Any]:
        import hashlib
        import json

        from app.core.database import open_backend_service_transaction

        if not grievance_id:
            return {"persisted": False, "packet_id": None, "reason": "missing_grievance_uuid"}
        digest = hashlib.sha256(f"{case_ref}|{packet_id}|{kind}".encode()).hexdigest()
        with open_backend_service_transaction(self._settings) as conn:
            conn.execute(
                """
                INSERT INTO app.v4_independent_review_entries (
                    packet_id, packet_version, grievance_id, epoch,
                    packet_digest, packet_payload, status,
                    due_supervisor_action, formal_adjudication_required
                ) VALUES (
                    %s, 1, %s::uuid, %s,
                    %s, %s::jsonb, 'PENDING',
                    true, false
                )
                ON CONFLICT (packet_id) DO NOTHING
                """,
                (
                    packet_id,
                    grievance_id,
                    epoch,
                    digest,
                    json.dumps(payload),
                ),
            )
        return {"persisted": True, "packet_id": packet_id, "reason": "enqueued_v4_review"}


class CoreCaseStateReader:
    """Implements loksuno-voice `CaseStateReader` against real authorized grievance state."""

    def __init__(self, reader: CoreCaseReader) -> None:
        self._reader = reader

    def read_case_state(self, case_ref: str) -> dict[str, Any] | None:
        snap = self._reader.get_case_snapshot(case_ref)
        if not snap:
            return None
        return {
            "case_ref": snap["case_ref"],
            "grievance_id": snap.get("grievance_id"),
            "case_version": int(snap["version"]),
            "case_status": "active" if snap.get("status") not in ("CLOSED", "RESOLVED", "REJECTED") else "closed",
            "consent_active": bool(snap.get("voice_consent_active", False)),
            "opted_out": bool(snap.get("voice_opted_out", False)),
            "declined": bool(snap.get("voice_declined", False)),
            "already_answered": bool(snap.get("verification_answered", False)),
            "deadline_epoch": snap.get("deadline_epoch"),
            "uncertain_transport": bool(snap.get("uncertain_transport", False)),
            "department_id": snap.get("department_id"),
            "department_uuid": snap.get("department_uuid"),
            "preferred_language": snap.get("preferred_language", "en"),
            "cycle_id": snap.get("cycle_id"),
            "sensitive": bool(snap.get("sensitive", False)),
            "identity_hiding": bool(snap.get("identity_hiding", False)),
            "owner_user_id": snap.get("owner_user_id"),
            "epoch": int(snap.get("epoch") or 1),
        }


class CoreGrievanceSourceAdapter:
    """Implements loksuno-voice `GrievanceSourceAdapter` with sensitive/identity-hiding protection."""

    def __init__(self, reader: CoreCaseReader) -> None:
        self._reader = reader

    def _safe_text(self, snap: dict[str, Any], value: str | None) -> str:
        if not value:
            return ""
        if snap.get("sensitive") or snap.get("identity_hiding"):
            # Strip personal identifiers / emails / phone numbers before leaving the core boundary.
            return re.sub(r"\S+@\S+|\+?\d[\d .()-]{6,}\d", "[redacted]", value)[:240]
        return value[:400]

    def load_objective(self, case_ref: str) -> dict[str, Any] | None:
        snap = self._reader.get_case_snapshot(case_ref)
        if not snap:
            return None
        sensitive = bool(snap.get("sensitive") or snap.get("identity_hiding"))
        return {
            "case_ref": snap["case_ref"],
            "case_version": int(snap["version"]),
            "department_id": snap.get("department_id"),
            "summary": self._safe_text(snap, snap.get("summary") or ""),
            "missing_fields": list(snap.get("missing_fields") or []),
            "sensitive_or_identity_hiding": sensitive,
            "requires_officer_review": sensitive,
        }

    def load_verification_objective(self, case_ref: str) -> dict[str, Any] | None:
        snap = self._reader.get_case_snapshot(case_ref)
        if not snap or not snap.get("cycle_id"):
            return None
        sensitive = bool(snap.get("sensitive") or snap.get("identity_hiding"))
        return {
            "case_ref": snap["case_ref"],
            "case_version": int(snap["version"]),
            "department_id": snap.get("department_id"),
            "cycle_id": str(snap["cycle_id"]),
            "reported_problem": self._safe_text(snap, snap.get("summary") or ""),
            "reported_corrective_action": self._safe_text(snap, snap.get("corrective_action") or ""),
            "permitted_evidence_summary": self._safe_text(snap, snap.get("evidence_summary") or ""),
            "deadline_epoch": snap.get("deadline_epoch"),
            "sensitive_or_identity_hiding": sensitive,
            "requires_officer_review": sensitive,
        }


class IntakeDependencies(Protocol):
    """Real core intake operations injected in production (mocked cleanly in offline tests)."""

    def load_category(self, settings: Settings, category_id: str) -> dict[str, Any] | None: ...

    def resolve_taluka_jurisdiction_id(self, settings: Settings, taluka_name: str) -> uuid.UUID | None: ...

    def assert_eligible(self, settings: Settings, citizen: AuthenticatedCitizen) -> None: ...

    def submit_manual(
        self,
        settings: Settings,
        citizen: AuthenticatedCitizen,
        payload: CreateGrievanceRequest,
        idempotency_key: str,
    ) -> dict[str, Any]: ...


class PostgresIntakeDependencies:
    """Production adapter calling the actual LokSuno `grievance_intake_service` & `citizen_service`."""

    def load_category(self, settings: Settings, category_id: str) -> dict[str, Any] | None:
        from app.core.database import open_backend_service_transaction

        with open_backend_service_transaction(settings) as conn:
            pol = grievance_intake_service.load_category_policy(
                conn,
                category_id=category_id,
                strict_hackfusion_profile=settings.hackfusion_strict_profile,
            )
            return {
                "category_id": pol.category_id,
                "department_id": str(pol.department_id),
                "sensitive": pol.sensitive,
                "identity_hiding": pol.identity_hiding,
            }

    def resolve_taluka_jurisdiction_id(self, settings: Settings, taluka_name: str) -> uuid.UUID | None:
        from app.core.database import open_backend_service_transaction

        with open_backend_service_transaction(settings) as conn:
            row = conn.execute(
                """
                SELECT id
                FROM app.jurisdictions
                WHERE jurisdiction_level = 'TALUKA'
                  AND LOWER(name) = LOWER(%s)
                LIMIT 1;
                """,
                (taluka_name,),
            ).fetchone()
            return row[0] if row else None

    def assert_eligible(self, settings: Settings, citizen: AuthenticatedCitizen) -> None:
        from app.core.database import open_rls_transaction

        with open_rls_transaction(citizen.user_id, settings=settings) as conn:
            citizen_service.assert_citizen_submission_eligible(conn, citizen.user_id, settings)

    def submit_manual(
        self,
        settings: Settings,
        citizen: AuthenticatedCitizen,
        payload: CreateGrievanceRequest,
        idempotency_key: str,
    ) -> dict[str, Any]:
        created, _was_created = grievance_intake_service.create_manual_grievance_idempotent(
            citizen,
            payload,
            settings,
            idempotency_key=idempotency_key,
        )
        return created.model_dump() if hasattr(created, "model_dump") else dict(created)


class CoreInboundIntakeAdapter:
    """Nanded-only voice draft intake reusing existing category policy & citizen submission idempotency."""

    def __init__(self, deps: IntakeDependencies | None = None) -> None:
        self._deps = deps or PostgresIntakeDependencies()

    def validate_voice_draft(self, settings: Settings, *, category_id: str, taluka: str) -> dict[str, Any]:
        canonical_taluka = normalize_nanded_taluka(taluka)
        if canonical_taluka is None:
            raise HTTPException(
                status_code=status.HTTP_400_BAD_REQUEST,
                detail="Voice intake is restricted to the 16 Nanded district talukas.",
            )
        cat = self._deps.load_category(settings, category_id)
        if not cat:
            raise HTTPException(
                status_code=status.HTTP_400_BAD_REQUEST,
                detail="Unknown grievance category_id; voice never invents categories.",
            )
        return {"taluka": canonical_taluka, "category": cat}

    def submit_confirmed_draft(
        self,
        settings: Settings,
        citizen: AuthenticatedCitizen,
        *,
        draft: dict[str, Any],
        human_confirmed: bool,
        idempotency_key: str,
    ) -> dict[str, Any]:
        if not human_confirmed:
            raise HTTPException(
                status_code=status.HTTP_400_BAD_REQUEST,
                detail="Explicit human confirmation is required before filing a grievance.",
            )
        self._deps.assert_eligible(settings, citizen)
        raw_jid = draft.get("jurisdiction_id")
        jurisdiction_id = uuid.UUID(str(raw_jid)) if raw_jid else self._deps.resolve_taluka_jurisdiction_id(settings, draft["taluka"])
        if jurisdiction_id is None:
            raise HTTPException(
                status_code=status.HTTP_400_BAD_REQUEST,
                detail="Unable to resolve canonical Nanded taluka jurisdiction_id for submission.",
            )
        payload = CreateGrievanceRequest(
            title=draft["title"],
            description=draft["description"],
            category_id=draft["category_id"],
            subcategory=str(draft.get("subcategory") or "General"),
            jurisdiction_id=jurisdiction_id,
            locality=draft["locality"],
            desired_outcome=draft.get("desired_outcome"),
        )
        return self._deps.submit_manual(settings, citizen, payload, idempotency_key)


class StatusReader(Protocol):
    def get_detail(self, settings: Settings, citizen: AuthenticatedCitizen, grievance_id: uuid.UUID) -> dict[str, Any]: ...


class PostgresStatusReader:
    def get_detail(self, settings: Settings, citizen: AuthenticatedCitizen, grievance_id: uuid.UUID) -> dict[str, Any]:
        detail = citizen_service.get_citizen_grievance_detail(citizen, str(grievance_id), settings)
        return detail.model_dump() if hasattr(detail, "model_dump") else dict(detail)


class CoreInboundStatusAdapter:
    """Citizen-scoped grievance status adapter — NEVER trusts caller ID, phone, or tracking ref alone."""

    def __init__(self, reader: StatusReader | None = None) -> None:
        self._reader = reader or PostgresStatusReader()

    def get_citizen_safe_status(
        self,
        settings: Settings,
        *,
        citizen: AuthenticatedCitizen | None,
        grievance_id: uuid.UUID,
    ) -> dict[str, Any]:
        if citizen is None:
            raise HTTPException(
                status_code=status.HTTP_401_UNAUTHORIZED,
                detail="Authenticated citizen identity is required for status disclosure.",
            )
        detail = self._reader.get_detail(settings, citizen, grievance_id)
        return {
            "grievance_id": str(detail.get("grievance_id") or grievance_id),
            "reference_code": detail.get("reference_code"),
            "status_label": detail.get("status_label") or detail.get("status"),
            "updated_at": detail.get("updated_at"),
        }


class CoreWhatsAppHandoffAdapter:
    """Reuses canonical `app.features.whatsapp.service` guards (zero parallel sender paths)."""

    def evaluate_and_plan(
        self,
        settings: Settings,
        *,
        recipient_e164: str,
        contact_preferred_channel: ChannelPreference,
        has_valid_email: bool,
        has_verified_consented_whatsapp: bool,
        budget: WhatsAppBudgetState,
    ) -> dict[str, Any]:
        if not settings.whatsapp_enabled:
            return {"allowed": False, "reason": "WHATSAPP_DISABLED", "channels": [], "send_executed": False}
        if not is_recipient_allowlisted(settings, recipient_e164):
            return {"allowed": False, "reason": "RECIPIENT_NOT_ALLOWLISTED", "channels": [], "send_executed": False}
        budget_ok, budget_err = check_budget_and_rate_limits(settings, budget)
        if not budget_ok:
            return {"allowed": False, "reason": budget_err or "BUDGET_BLOCKED", "channels": [], "send_executed": False}
        channels = select_dispatch_channels(
            contact_preferred_channel=contact_preferred_channel,
            officer_requested_channel="whatsapp",
            has_valid_email=has_valid_email,
            has_verified_consented_whatsapp=has_verified_consented_whatsapp,
        )
        if "whatsapp" not in channels:
            return {"allowed": False, "reason": "WHATSAPP_OPT_IN_OR_VERIFICATION_MISSING", "channels": channels, "send_executed": False}
        return {
            "allowed": True,
            "reason": "ELIGIBLE_PENDING_DISPATCH",
            "channels": channels,
            "send_executed": False,
            "live_send_enabled": bool(settings.whatsapp_send_enabled),
        }
