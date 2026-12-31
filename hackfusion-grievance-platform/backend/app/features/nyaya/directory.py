"""Verified Referral Partner Directory service (Nyaya Module 2).

Logically separate from `app.field_contacts` (municipal contractors).
Distinguishes:
- STATUTORY_AUTHORITY (Police, IC/LC, CWC, Cybercrime, Municipal Disciplinary)
- SUPPORT_PARTNER (DLSA, counselling, victim support — NEVER legal outcome authority)

Hard rule:
  Synthetic, unverified, pending, inactive, or expired partners are NEVER eligible
  for live external referral dispatch.
"""

from __future__ import annotations

import csv
import io
import threading
import uuid
from datetime import UTC, datetime
from typing import Any

from app.features.nyaya.module2_schemas import (
    PartnerImportPreviewResult,
    ReferralPartnerCreate,
    ReferralPartnerView,
)
from app.features.nyaya.pg_store import pg_list_partners, pg_upsert_partner
from app.features.nyaya.schemas import ALL_SENSITIVE_CONCERN_LABELS

_VALID_CONCERNS = frozenset(ALL_SENSITIVE_CONCERN_LABELS)


def is_eligible_for_live_referral(
    partner: ReferralPartnerView,
    *,
    now: datetime | None = None,
) -> bool:
    """Only active, verified, non-expired, VERIFIED_REAL records qualify for live dispatch."""
    ts = now or datetime.now(UTC)
    if partner.data_origin != "VERIFIED_REAL":
        return False
    if partner.verification_status != "VERIFIED":
        return False
    if not partner.is_active:
        return False
    if partner.expires_at is not None and partner.expires_at <= ts:
        return False
    return True


_SEED_SYNTHETIC_PARTNERS: tuple[dict[str, Any], ...] = (
    {
        "partner_code": "SYN-STAT-POLICE-01",
        "organization_name": "Nanded Women & Safety Police Unit (SYNTHETIC DEMO)",
        "partner_class": "STATUTORY_AUTHORITY",
        "authority_type": "Police Specialized Unit",
        "can_determine_legal_outcome": True,
        "legal_jurisdiction": "Nanded District",
        "geographic_coverage": ["Nanded", "Nanded Waghala", "Nanded District"],
        "complaint_types_handled": ["physical_abuse", "domestic_abuse", "sexual_harassment", "threats_intimidation"],
        "eligibility_requirements": "Incident within Nanded district jurisdiction.",
        "authorized_referral_channels": ["official_portal", "formal_written"],
        "official_email": "demo-police-invalid@example.invalid",
        "official_phone": "0000000000",
        "verification_status": "VERIFIED",
        "is_active": True,
        "data_origin": "SYNTHETIC_DEMO",
    },
    {
        "partner_code": "SYN-STAT-IC-01",
        "organization_name": "Municipal Internal Committee — PoSH (SYNTHETIC DEMO)",
        "partner_class": "STATUTORY_AUTHORITY",
        "authority_type": "Internal Committee / Local Committee",
        "can_determine_legal_outcome": True,
        "legal_jurisdiction": "Nanded Municipal",
        "geographic_coverage": ["Nanded", "Nanded Waghala", "Nanded District"],
        "complaint_types_handled": ["sexual_harassment", "workplace_harassment"],
        "eligibility_requirements": "Workplace-related complaint involving municipal staff or premises.",
        "authorized_referral_channels": ["formal_written"],
        "official_email": "demo-ic-invalid@example.invalid",
        "official_phone": "0000000000",
        "verification_status": "VERIFIED",
        "is_active": True,
        "data_origin": "SYNTHETIC_DEMO",
    },
    {
        "partner_code": "SYN-STAT-CWC-01",
        "organization_name": "District Child Welfare Committee (SYNTHETIC DEMO)",
        "partner_class": "STATUTORY_AUTHORITY",
        "authority_type": "Child Protection Authority",
        "can_determine_legal_outcome": True,
        "legal_jurisdiction": "Nanded District",
        "geographic_coverage": ["Nanded", "Nanded Waghala", "Nanded District"],
        "complaint_types_handled": ["child_protection"],
        "eligibility_requirements": "Concerns involving any minor under 18 years.",
        "authorized_referral_channels": ["official_portal", "formal_written"],
        "official_email": "demo-cwc-invalid@example.invalid",
        "official_phone": "1098",
        "verification_status": "VERIFIED",
        "is_active": True,
        "data_origin": "SYNTHETIC_DEMO",
    },
    {
        "partner_code": "SYN-STAT-CYBER-01",
        "organization_name": "Nanded Cyber Crime Cell (SYNTHETIC DEMO)",
        "partner_class": "STATUTORY_AUTHORITY",
        "authority_type": "Cybercrime Authority",
        "can_determine_legal_outcome": True,
        "legal_jurisdiction": "Nanded District",
        "geographic_coverage": ["Nanded", "Nanded Waghala", "Nanded District"],
        "complaint_types_handled": ["cyber_harassment", "threats_intimidation"],
        "eligibility_requirements": "Online harassment, impersonation, morphing, or digital threats.",
        "authorized_referral_channels": ["official_portal"],
        "official_email": "demo-cyber-invalid@example.invalid",
        "official_phone": "1930",
        "verification_status": "VERIFIED",
        "is_active": True,
        "data_origin": "SYNTHETIC_DEMO",
    },
    {
        "partner_code": "SYN-STAT-DISC-01",
        "organization_name": "Municipal Disciplinary Authority (SYNTHETIC DEMO)",
        "partner_class": "STATUTORY_AUTHORITY",
        "authority_type": "Municipal Disciplinary Authority",
        "can_determine_legal_outcome": True,
        "legal_jurisdiction": "Nanded Municipal",
        "geographic_coverage": ["Nanded", "Nanded Waghala", "Nanded District"],
        "complaint_types_handled": ["corruption_abuse_of_authority", "workplace_harassment", "discrimination"],
        "eligibility_requirements": "Alleged misconduct or abuse of authority by municipal personnel.",
        "authorized_referral_channels": ["formal_written"],
        "official_email": "demo-disc-invalid@example.invalid",
        "verification_status": "VERIFIED",
        "is_active": True,
        "data_origin": "SYNTHETIC_DEMO",
    },
    {
        "partner_code": "SYN-SUP-DLSA-01",
        "organization_name": "District Legal Services Authority — Support Desk (SYNTHETIC DEMO)",
        "partner_class": "SUPPORT_PARTNER",
        "authority_type": "Legal Aid Service",
        "can_determine_legal_outcome": False,
        "legal_jurisdiction": "Nanded District",
        "geographic_coverage": ["Nanded", "Nanded Waghala", "Nanded District"],
        "complaint_types_handled": [
            "sexual_harassment",
            "domestic_abuse",
            "discrimination",
            "physical_abuse",
            "other_sensitive_legal",
        ],
        "eligibility_requirements": "Free legal guidance & representation eligibility assessment.",
        "authorized_referral_channels": ["formal_written", "in_person"],
        "official_email": "demo-dlsa-invalid@example.invalid",
        "verification_status": "VERIFIED",
        "is_active": True,
        "data_origin": "SYNTHETIC_DEMO",
    },
    {
        "partner_code": "SYN-SUP-COUNSEL-01",
        "organization_name": "Civic Support Counselling Centre (SYNTHETIC DEMO)",
        "partner_class": "SUPPORT_PARTNER",
        "authority_type": "Authorized Counselling Service",
        "can_determine_legal_outcome": False,
        "legal_jurisdiction": "Nanded District",
        "geographic_coverage": ["Nanded", "Nanded Waghala", "Nanded District"],
        "complaint_types_handled": ["domestic_abuse", "sexual_harassment", "workplace_harassment", "child_protection"],
        "eligibility_requirements": "Voluntary trauma-informed support.",
        "authorized_referral_channels": ["warm_handoff"],
        "official_email": "demo-counsel-invalid@example.invalid",
        "verification_status": "VERIFIED",
        "is_active": True,
        "data_origin": "SYNTHETIC_DEMO",
    },
)


class NyayaReferralDirectoryService:
    """Thread-safe referral partner directory with validation, dedupe, CSV import & audit logs."""

    def __init__(self, *, seed_synthetic: bool = True, use_postgres: bool = False) -> None:
        self._lock = threading.Lock()
        self._use_postgres = use_postgres
        self._partners: dict[uuid.UUID, ReferralPartnerView] = {}
        self._by_code: dict[str, uuid.UUID] = {}
        self._audit_logs: list[dict[str, Any]] = []
        if seed_synthetic:
            for item in _SEED_SYNTHETIC_PARTNERS:
                self.upsert_partner(ReferralPartnerCreate(**item), actor_user_id=None)

    def upsert_partner(
        self,
        payload: ReferralPartnerCreate,
        *,
        actor_user_id: uuid.UUID | None,
    ) -> ReferralPartnerView:
        # Enforce invariant: support partners can NEVER determine legal outcomes
        if payload.partner_class == "SUPPORT_PARTNER" and payload.can_determine_legal_outcome:
            raise ValueError("SUPPORT_PARTNER records cannot determine legal outcomes.")

        now = datetime.now(UTC)
        with self._lock:
            existing_id = self._by_code.get(payload.partner_code.strip().upper())
            if existing_id is not None:
                prev = self._partners[existing_id]
                pid = prev.partner_id
                created_at = prev.created_at
                action = "UPDATE_PARTNER"
            else:
                pid = uuid.uuid4()
                created_at = now
                action = "CREATE_PARTNER"

            verified_at = now if payload.verification_status == "VERIFIED" else None
            view = ReferralPartnerView(
                partner_id=pid,
                **payload.model_dump(),
                verified_at=verified_at,
                eligible_for_live_referral=False,
                created_at=created_at,
                updated_at=now,
            )
            view = view.model_copy(
                update={"eligible_for_live_referral": is_eligible_for_live_referral(view, now=now)}
            )
            self._partners[pid] = view
            self._by_code[payload.partner_code.strip().upper()] = pid
            self._audit_logs.append(
                {
                    "id": str(uuid.uuid4()),
                    "partner_id": str(pid),
                    "partner_code": payload.partner_code,
                    "action": action,
                    "actor_user_id": str(actor_user_id) if actor_user_id else None,
                    "data_origin": payload.data_origin,
                    "verification_status": payload.verification_status,
                    "occurred_at": now.isoformat(),
                }
            )
        if self._use_postgres:
            pg_upsert_partner(view)
        return view

    def search_partners(
        self,
        *,
        jurisdiction: str | None = None,
        concern_type: str | None = None,
        partner_class: str | None = None,
        verification_status: str | None = None,
        data_origin: str | None = None,
        only_active: bool = True,
        only_live_eligible: bool = False,
    ) -> list[ReferralPartnerView]:
        now = datetime.now(UTC)
        if self._use_postgres:
            items = [
                ReferralPartnerView(eligible_for_live_referral=False, **r)
                for r in pg_list_partners()
            ]
        else:
            with self._lock:
                items = list(self._partners.values())

        results: list[ReferralPartnerView] = []
        for p in items:
            live_ok = is_eligible_for_live_referral(p, now=now)
            p_view = p.model_copy(update={"eligible_for_live_referral": live_ok})
            if only_active and not p_view.is_active:
                continue
            if only_live_eligible and not live_ok:
                continue
            if partner_class and p_view.partner_class != partner_class:
                continue
            if verification_status and p_view.verification_status != verification_status:
                continue
            if data_origin and p_view.data_origin != data_origin:
                continue
            if jurisdiction:
                j_norm = jurisdiction.strip().casefold()
                exact_jur = p_view.legal_jurisdiction.strip().casefold() == j_norm
                exact_cov = any(g.strip().casefold() == j_norm for g in p_view.geographic_coverage)
                if not (exact_jur or exact_cov):
                    continue
            if concern_type and concern_type not in p_view.complaint_types_handled:
                continue
            results.append(p_view)

        results.sort(key=lambda x: (x.partner_class, x.organization_name))
        return results

    def import_csv(
        self,
        csv_text: str,
        *,
        commit: bool = False,
        actor_user_id: uuid.UUID | None = None,
    ) -> PartnerImportPreviewResult:
        reader = csv.DictReader(io.StringIO(csv_text.strip()))
        valid_payloads: list[ReferralPartnerCreate] = []
        errors: list[dict[str, Any]] = []
        duplicates: list[str] = []
        seen_in_file: set[str] = set()
        would_create = 0
        would_update = 0

        for idx, row in enumerate(reader, start=2):
            code = (row.get("partner_code") or "").strip().upper()
            if not code:
                errors.append({"row": idx, "error": "Missing partner_code"})
                continue
            if code in seen_in_file:
                duplicates.append(code)
                errors.append({"row": idx, "error": f"Duplicate partner_code in file: {code}"})
                continue
            seen_in_file.add(code)

            try:
                concerns = [
                    c.strip()
                    for c in (row.get("complaint_types_handled") or "").split("|")
                    if c.strip()
                ]
                invalid_concerns = [c for c in concerns if c not in _VALID_CONCERNS]
                if invalid_concerns:
                    raise ValueError(f"Unknown concern label(s): {invalid_concerns}")
                payload = ReferralPartnerCreate(
                    partner_code=code,
                    organization_name=(row.get("organization_name") or "").strip(),
                    partner_class=(row.get("partner_class") or "").strip(),  # type: ignore[arg-type]
                    authority_type=(row.get("authority_type") or "").strip(),
                    can_determine_legal_outcome=(
                        str(row.get("can_determine_legal_outcome") or "").strip().lower() in {"true", "1", "yes"}
                    ),
                    legal_jurisdiction=(row.get("legal_jurisdiction") or "").strip(),
                    geographic_coverage=[
                        g.strip() for g in (row.get("geographic_coverage") or "").split("|") if g.strip()
                    ],
                    complaint_types_handled=concerns,  # type: ignore[arg-type]
                    eligibility_requirements=(row.get("eligibility_requirements") or "").strip(),
                    authorized_referral_channels=[
                        ch.strip() for ch in (row.get("authorized_referral_channels") or "").split("|") if ch.strip()
                    ],
                    official_email=(row.get("official_email") or "").strip() or None,
                    official_phone=(row.get("official_phone") or "").strip() or None,
                    source_url=(row.get("source_url") or "").strip() or None,
                    verification_status=(row.get("verification_status") or "UNVERIFIED").strip().upper(),  # type: ignore[arg-type]
                    is_active=str(row.get("is_active") or "").strip().lower() in {"true", "1", "yes"},
                    data_origin=(row.get("data_origin") or "SYNTHETIC_DEMO").strip().upper(),  # type: ignore[arg-type]
                )
                if payload.partner_class == "SUPPORT_PARTNER" and payload.can_determine_legal_outcome:
                    raise ValueError("SUPPORT_PARTNER cannot determine legal outcomes.")
            except Exception as exc:  # noqa: BLE001
                errors.append({"row": idx, "partner_code": code, "error": str(exc)})
                continue

            with self._lock:
                if code in self._by_code:
                    duplicates.append(code)
                    would_update += 1
                else:
                    would_create += 1
            valid_payloads.append(payload)

        if commit and valid_payloads:
            for p in valid_payloads:
                self.upsert_partner(p, actor_user_id=actor_user_id)

        return PartnerImportPreviewResult(
            valid_rows=len(valid_payloads),
            invalid_rows=len(errors),
            duplicates_detected=sorted(set(duplicates)),
            errors=errors,
            would_create=would_create,
            would_update=would_update,
            committed=bool(commit and valid_payloads),
        )

    def list_audit_logs(self) -> list[dict[str, Any]]:
        with self._lock:
            return list(self._audit_logs)
