"""Transactional PostgreSQL data-access services for LokSuno citizen API."""

from __future__ import annotations

import re
import uuid

import psycopg.errors
from fastapi import HTTPException, status

from app.core.auth import AuthenticatedCitizen
from app.core.config import Settings
from app.core.database import open_rls_transaction
from app.features.audit.schemas import AuditEventInput
from app.features.audit.service import record_audit_event
from app.schemas.citizen import (
    AreaSearchRequest,
    AreaSearchResponse,
    CategoryMasterItem,
    CitizenHeatmapResponse,
    CitizenMapLayersResponse,
    CitizenProfileResponse,
    CreateGrievanceRequest,
    GrievanceAttachmentItem,
    GrievanceDetailResponse,
    GrievanceFilterGroup,
    GrievanceListItem,
    GrievanceListResponse,
    GrievanceLocationDetail,
    GrievanceStatusHistoryItem,
    GrievanceSummaryCounts,
    JurisdictionItem,
    PolicyIntakeFieldItem,
    RadiusSearchResponse,
    UpdateCitizenProfileRequest,
    status_to_filter_group,
    status_to_label,
)
from app.services.citizen_geo_service import (
    get_citizen_heatmap as _geo_get_citizen_heatmap,
)
from app.services.citizen_geo_service import (
    get_citizen_map_layers as _geo_get_citizen_map_layers,
)
from app.services.citizen_geo_service import (
    search_citizen_grievances_within_area as _geo_search_area,
)
from app.services.citizen_geo_service import (
    search_citizen_grievances_within_radius as _geo_search_radius,
)
from app.services.contact_verification_service import get_phone_otp_availability
from app.services.grievance_intake_service import create_manual_grievance_idempotent

_DEFAULT_TZ = "Asia/Kolkata"
_PHONE_VALID_RE = re.compile(r"^\+?[1-9][0-9]{9,14}$")
_IN_PIN_VALID_RE = re.compile(r"^[1-9][0-9]{5}$")


def _parse_enrollment_cutoff(settings: Settings) -> object:
    from datetime import UTC, datetime

    raw = (settings.citizen_enrollment_cutoff_at or "").strip()
    if not raw:
        return None
    try:
        dt = datetime.fromisoformat(raw.replace("Z", "+00:00"))
        return dt if dt.tzinfo is not None else dt.replace(tzinfo=UTC)
    except ValueError:
        return None


def is_phone_verification_required_for_user(
    settings: Settings,
    *,
    profile_created_at: object = None,
) -> bool:
    """Evaluate explicit staged rollout policy for mobile OTP verification.

    - "optional": existing & new users retain access once profile fields + email are complete.
    - "new_users_only": users created before citizen_enrollment_cutoff_at are grandfathered;
                        users created at/after cutoff MUST verify mobile OTP.
    - "required": strict gate — all users MUST verify mobile OTP before submitting.
    """
    policy = settings.citizen_phone_verification_policy
    if policy == "optional":
        return False
    if policy == "required":
        return True
    # new_users_only
    cutoff = _parse_enrollment_cutoff(settings)
    if cutoff is None:
        return True
    if profile_created_at is None:
        return True
    try:
        return bool(profile_created_at >= cutoff)  # type: ignore[operator]
    except TypeError:
        return True


def evaluate_profile_completion(
    *,
    display_name: str | None,
    email_verified: bool,
    phone_verified: bool,
    verified_phone_e164: str | None,
    contact_phone: str | None,
    country_code: str,
    home_state_name: str | None,
    home_district_name: str | None,
    home_district_jurisdiction_id: uuid.UUID | None,
    home_jurisdiction_id: uuid.UUID | None,
    home_locality: str | None,
    home_postal_code: str | None,
    require_phone_verification: bool = False,
    home_taluka_name: str | None = None,
    strict_nanded: bool = False,
) -> tuple[bool, bool, bool, list[str]]:
    """Compute (profile_fields_complete, profile_complete, submission_eligible, missing).

    Strictly separates:
      - profile_fields_complete: all required identity/address/phone fields present & valid
      - profile_complete: profile_fields_complete AND email_verified
      - phone_verified: strictly true ONLY after genuine OTP confirmation
      - submission_eligible: profile_complete AND (phone_verified if required by policy)
    """
    missing: list[str] = []
    if not display_name or len(display_name.strip()) < 2:
        missing.append("full_name")
    if not contact_phone or not _PHONE_VALID_RE.match(contact_phone.strip()):
        missing.append("contact_phone")
    if not country_code or len(country_code.strip()) != 2:
        missing.append("country_code")
    if not home_state_name or len(home_state_name.strip()) < 2:
        missing.append("home_state")
    if not home_district_jurisdiction_id and (
        not home_district_name or len(home_district_name.strip()) < 2
    ):
        missing.append("home_district")
    if home_jurisdiction_id is None:
        missing.append("home_taluka")
    elif strict_nanded:
        from app.services.canonical_catalog_service import is_canonical_nanded_taluka

        if not is_canonical_nanded_taluka(home_taluka_name):
            missing.append("home_taluka_nanded_scope")
    if not home_locality or len(home_locality.strip()) < 2:
        missing.append("home_locality")
    if country_code.upper() == "IN":
        if not home_postal_code or not _IN_PIN_VALID_RE.match(home_postal_code.strip()):
            missing.append("home_postal_code")

    fields_complete = len(missing) == 0
    if not email_verified:
        missing.append("email_verification")
    profile_complete = fields_complete and email_verified

    phone_ok = bool(phone_verified and verified_phone_e164)
    if not phone_ok:
        missing.append("phone_verification")

    submission_eligible = profile_complete and (phone_ok if require_phone_verification else True)
    return fields_complete, profile_complete, submission_eligible, missing


def _derive_identity_level(
    *,
    email_verified: bool,
    phone_verified: bool,
    persisted_level: str | None = None,
) -> str:
    if persisted_level == "government_verified":
        return "government_verified"
    if email_verified and phone_verified:
        return "email_and_phone"
    if email_verified:
        return "email"
    if phone_verified:
        return "phone"
    return "none"


def _build_citizen_profile_response(
    citizen: AuthenticatedCitizen,
    row: tuple[object, ...] | None,
    settings: Settings,
    *,
    home_taluka_name: str | None = None,
    home_district_name: str | None = None,
    schema_extended: bool = False,
) -> CitizenProfileResponse:
    otp_avail = get_phone_otp_availability(settings)

    if row is None:
        require_phone = is_phone_verification_required_for_user(settings, profile_created_at=None)
        fields_ok, is_complete, eligible, missing = evaluate_profile_completion(
            display_name=None,
            email_verified=False,
            phone_verified=False,
            verified_phone_e164=None,
            contact_phone=None,
            country_code="IN",
            home_state_name=settings.deployment_state_name or "Maharashtra",
            home_district_name=None,
            home_district_jurisdiction_id=None,
            home_jurisdiction_id=None,
            home_locality=None,
            home_postal_code=None,
            require_phone_verification=require_phone,
        )
        return CitizenProfileResponse(
            id=citizen.user_id,
            email=citizen.email,
            display_name=None,
            preferred_language="en",
            profile_complete=is_complete,
            profile_fields_complete=fields_ok,
            submission_eligible=eligible,
            phone_verification_required=require_phone,
            phone_verification_policy=settings.citizen_phone_verification_policy,
            missing_profile_requirements=missing,
            country_code="IN",
            home_district_name="",
            home_state_name=settings.deployment_state_name or "Maharashtra",
            email_verified=False,
            phone_verified=False,
            identity_verification_level="none",
            phone_otp_available=otp_avail.available,
            phone_otp_unavailable_reason=otp_avail.reason,
            schema_extended=schema_extended,
        )

    display_name = (
        row[1] if isinstance(row[1], str) else (str(row[1]) if row[1] is not None else None)
    )
    contact_phone = str(row[5]) if len(row) > 5 and row[5] is not None else None
    home_jur_id = row[6] if len(row) > 6 else None
    home_locality = str(row[7]) if len(row) > 7 and row[7] is not None else None
    home_postal = str(row[8]) if len(row) > 8 and row[8] is not None else None
    resolved_taluka = str(row[9]) if len(row) > 9 and row[9] is not None else home_taluka_name

    if schema_extended and len(row) >= 25:
        country_code = str(row[10] or "IN").upper()
        residency_status = str(row[11]) if row[11] is not None else None
        state_name = str(row[12] or settings.deployment_state_name or "Maharashtra")
        district_jur_id = row[13]
        district_name = (
            str(row[14]) if row[14] is not None else (home_district_name or "")
        )
        street_address = str(row[15]) if row[15] is not None else None
        gender = str(row[16]) if row[16] is not None else None
        email_verified = bool(row[17])
        email_verified_at = row[18]
        phone_verified = bool(row[19])
        phone_verified_at = row[20]
        verified_phone_e164 = str(row[21]) if row[21] is not None else None
        persisted_level = str(row[22]) if row[22] is not None else None
        persisted_complete = bool(row[23])
    else:
        country_code = "IN"
        residency_status = None
        state_name = settings.deployment_state_name or "Maharashtra"
        district_jur_id = None
        district_name = home_district_name or ""
        street_address = None
        gender = None
        # Pre-migration schema: NEVER fabricate phone_verified or profile_complete
        email_verified = False
        email_verified_at = None
        phone_verified = False
        phone_verified_at = None
        verified_phone_e164 = None
        persisted_level = None
        persisted_complete = False

    require_phone = is_phone_verification_required_for_user(
        settings, profile_created_at=row[3] if len(row) > 3 else None
    )
    fields_ok, computed_complete, eligible, missing = evaluate_profile_completion(
        display_name=display_name,
        email_verified=email_verified,
        phone_verified=phone_verified,
        verified_phone_e164=verified_phone_e164,
        contact_phone=contact_phone,
        country_code=country_code,
        home_state_name=state_name,
        home_district_name=district_name or None,
        home_district_jurisdiction_id=district_jur_id,  # type: ignore[arg-type]
        home_jurisdiction_id=home_jur_id,  # type: ignore[arg-type]
        home_locality=home_locality,
        home_postal_code=home_postal,
        require_phone_verification=require_phone,
        home_taluka_name=resolved_taluka,
        strict_nanded=bool(settings.hackfusion_strict_profile),
    )
    # Keep profile_complete strictly separate from phone_verified.
    is_complete = bool(persisted_complete and computed_complete) if schema_extended else False
    submission_eligible = bool(is_complete and eligible) if schema_extended else False
    level = _derive_identity_level(
        email_verified=email_verified,
        phone_verified=phone_verified,
        persisted_level=persisted_level,
    )

    return CitizenProfileResponse(
        id=row[0],  # type: ignore[arg-type]
        email=citizen.email,
        display_name=display_name,
        preferred_language=row[2],  # type: ignore[arg-type]
        profile_complete=is_complete,
        profile_fields_complete=fields_ok,
        submission_eligible=submission_eligible,
        phone_verification_required=require_phone,
        phone_verification_policy=settings.citizen_phone_verification_policy,
        missing_profile_requirements=missing,
        country_code=country_code,
        residency_status=residency_status,  # type: ignore[arg-type]
        gender=gender,  # type: ignore[arg-type]
        contact_phone=contact_phone,
        verified_phone_e164=verified_phone_e164,
        home_jurisdiction_id=home_jur_id,  # type: ignore[arg-type]
        home_taluka_name=resolved_taluka,
        home_district_jurisdiction_id=district_jur_id,  # type: ignore[arg-type]
        home_district_name=district_name,
        home_state_name=state_name,
        home_locality=home_locality,
        home_postal_code=home_postal,
        street_address=street_address,
        email_verified=email_verified,
        email_verified_at=email_verified_at,  # type: ignore[arg-type]
        phone_verified=phone_verified,
        phone_verified_at=phone_verified_at,  # type: ignore[arg-type]
        identity_verification_level=level,  # type: ignore[arg-type]
        phone_otp_available=otp_avail.available,
        phone_otp_unavailable_reason=otp_avail.reason,
        schema_extended=schema_extended,
        created_at=row[3],  # type: ignore[arg-type]
        updated_at=row[4],  # type: ignore[arg-type]
    )


def get_citizen_profile(
    citizen: AuthenticatedCitizen,
    settings: Settings,
) -> CitizenProfileResponse:
    """Return current authenticated citizen profile strictly via RLS."""
    schema_extended = False
    home_district_name: str | None = None
    with open_rls_transaction(citizen.user_id, settings=settings) as conn:
        try:
            conn.execute("SAVEPOINT sp_profile_ext_read")
            row = conn.execute(
                """
                SELECT
                    p.id,
                    p.display_name,
                    p.preferred_language,
                    p.created_at,
                    p.updated_at,
                    p.contact_phone,
                    p.home_jurisdiction_id,
                    p.home_locality,
                    p.home_postal_code,
                    j.name AS home_taluka_name,
                    p.country_code,
                    p.residency_status,
                    p.home_state_name,
                    p.home_district_jurisdiction_id,
                    COALESCE(p.home_district_name, d.name) AS home_district_name,
                    p.street_address,
                    p.gender,
                    p.email_verified,
                    p.email_verified_at,
                    p.phone_verified,
                    p.phone_verified_at,
                    p.verified_phone_e164,
                    p.identity_verification_level,
                    p.profile_complete,
                    p.profile_completed_at
                FROM app.user_profiles p
                LEFT JOIN app.jurisdictions j ON j.id = p.home_jurisdiction_id
                LEFT JOIN app.jurisdictions d ON d.id = COALESCE(
                    p.home_district_jurisdiction_id, j.parent_jurisdiction_id
                )
                WHERE p.id = %s;
                """,
                (citizen.user_id,),
            ).fetchone()
            conn.execute("RELEASE SAVEPOINT sp_profile_ext_read")
            schema_extended = True
        except psycopg.errors.UndefinedColumn:
            conn.execute("ROLLBACK TO SAVEPOINT sp_profile_ext_read")
            try:
                conn.execute("SAVEPOINT sp_profile_base_read")
                row = conn.execute(
                    """
                    SELECT
                        p.id,
                        p.display_name,
                        p.preferred_language,
                        p.created_at,
                        p.updated_at,
                        p.contact_phone,
                        p.home_jurisdiction_id,
                        p.home_locality,
                        p.home_postal_code,
                        j.name AS home_taluka_name,
                        d.name AS parent_district_name
                    FROM app.user_profiles p
                    LEFT JOIN app.jurisdictions j ON j.id = p.home_jurisdiction_id
                    LEFT JOIN app.jurisdictions d ON d.id = j.parent_jurisdiction_id
                    WHERE p.id = %s;
                    """,
                    (citizen.user_id,),
                ).fetchone()
                conn.execute("RELEASE SAVEPOINT sp_profile_base_read")
                if row is not None and len(row) > 10 and row[10] is not None:
                    home_district_name = str(row[10])
            except psycopg.errors.UndefinedColumn:
                conn.execute("ROLLBACK TO SAVEPOINT sp_profile_base_read")
                row = conn.execute(
                    """
                    SELECT id, display_name, preferred_language, created_at, updated_at
                    FROM app.user_profiles
                    WHERE id = %s;
                    """,
                    (citizen.user_id,),
                ).fetchone()

    return _build_citizen_profile_response(
        citizen,
        row,
        settings,
        home_district_name=home_district_name,
        schema_extended=schema_extended,
    )


def upsert_citizen_profile(
    citizen: AuthenticatedCitizen,
    payload: UpdateCitizenProfileRequest,
    settings: Settings,
) -> CitizenProfileResponse:
    """Create or update permitted profile fields for the authenticated citizen only."""
    fields_set = payload.model_fields_set
    apply_phone = "contact_phone" in fields_set
    apply_jurisdiction = "home_jurisdiction_id" in fields_set
    apply_locality = "home_locality" in fields_set
    apply_postal = "home_postal_code" in fields_set
    apply_country = "country_code" in fields_set
    apply_residency = "residency_status" in fields_set
    apply_state = "home_state_name" in fields_set
    apply_district = "home_district_jurisdiction_id" in fields_set
    apply_street = "street_address" in fields_set
    apply_gender = "gender" in fields_set

    writes_extended_values = any(
        (
            apply_phone and payload.contact_phone is not None,
            apply_jurisdiction and payload.home_jurisdiction_id is not None,
            apply_locality and payload.home_locality is not None,
            apply_postal and payload.home_postal_code is not None,
        )
    )

    schema_extended = False
    with open_rls_transaction(citizen.user_id, settings=settings) as conn:
        home_taluka_name: str | None = None
        derived_district_id: uuid.UUID | None = None
        derived_district_name: str | None = None

        if apply_jurisdiction and payload.home_jurisdiction_id is not None:
            jur_row = conn.execute(
                """
                SELECT t.id, t.name, p.id, p.name
                FROM app.jurisdictions t
                LEFT JOIN app.jurisdictions p
                    ON p.id = t.parent_jurisdiction_id AND p.jurisdiction_level = 'DISTRICT'
                WHERE t.id = %s AND t.jurisdiction_level = 'TALUKA';
                """,
                (payload.home_jurisdiction_id,),
            ).fetchone()
            if jur_row is None:
                raise HTTPException(
                    status_code=status.HTTP_422_UNPROCESSABLE_CONTENT,
                    detail="Selected home taluka jurisdiction is invalid or inactive.",
                )
            home_taluka_name = str(jur_row[1])
            if settings.hackfusion_strict_profile:
                from app.services.canonical_catalog_service import require_canonical_nanded_taluka

                require_canonical_nanded_taluka(home_taluka_name, strict=True)
            if jur_row[2] is not None:
                derived_district_id = jur_row[2]
                derived_district_name = str(jur_row[3])

        if apply_district and payload.home_district_jurisdiction_id is not None:
            dist_row = conn.execute(
                """
                SELECT id, name
                FROM app.jurisdictions
                WHERE id = %s AND jurisdiction_level = 'DISTRICT';
                """,
                (payload.home_district_jurisdiction_id,),
            ).fetchone()
            if dist_row is None:
                raise HTTPException(
                    status_code=status.HTTP_422_UNPROCESSABLE_CONTENT,
                    detail="Selected home district jurisdiction is invalid.",
                )
            if derived_district_id is None:
                derived_district_id = dist_row[0]
                derived_district_name = str(dist_row[1])
            elif derived_district_id != dist_row[0]:
                raise HTTPException(
                    status_code=status.HTTP_422_UNPROCESSABLE_CONTENT,
                    detail="Selected taluka does not belong to the chosen district.",
                )

        # Validate Indian PIN code consistency when country_code is explicitly IN
        eff_country = (payload.country_code or "IN").upper()
        if apply_postal and payload.home_postal_code and eff_country == "IN":
            if not _IN_PIN_VALID_RE.match(payload.home_postal_code):
                raise HTTPException(
                    status_code=status.HTTP_422_UNPROCESSABLE_CONTENT,
                    detail="Indian PIN code must be a valid 6-digit number.",
                )

        try:
            conn.execute("SAVEPOINT sp_upsert_ext_profile")
            row = conn.execute(
                """
                INSERT INTO app.user_profiles (
                    id,
                    display_name,
                    preferred_language,
                    contact_phone,
                    home_jurisdiction_id,
                    home_locality,
                    home_postal_code,
                    country_code,
                    residency_status,
                    home_state_name,
                    home_district_jurisdiction_id,
                    home_district_name,
                    street_address,
                    gender
                )
                VALUES (%s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s)
                ON CONFLICT (id) DO UPDATE
                SET display_name = EXCLUDED.display_name,
                    preferred_language = EXCLUDED.preferred_language,
                    contact_phone = CASE
                        WHEN %s THEN EXCLUDED.contact_phone
                        ELSE app.user_profiles.contact_phone
                    END,
                    home_jurisdiction_id = CASE
                        WHEN %s THEN EXCLUDED.home_jurisdiction_id
                        ELSE app.user_profiles.home_jurisdiction_id
                    END,
                    home_locality = CASE
                        WHEN %s THEN EXCLUDED.home_locality
                        ELSE app.user_profiles.home_locality
                    END,
                    home_postal_code = CASE
                        WHEN %s THEN EXCLUDED.home_postal_code
                        ELSE app.user_profiles.home_postal_code
                    END,
                    country_code = CASE
                        WHEN %s THEN EXCLUDED.country_code
                        ELSE app.user_profiles.country_code
                    END,
                    residency_status = CASE
                        WHEN %s THEN EXCLUDED.residency_status
                        ELSE app.user_profiles.residency_status
                    END,
                    home_state_name = CASE
                        WHEN %s THEN EXCLUDED.home_state_name
                        ELSE app.user_profiles.home_state_name
                    END,
                    home_district_jurisdiction_id = CASE
                        WHEN %s THEN EXCLUDED.home_district_jurisdiction_id
                        ELSE app.user_profiles.home_district_jurisdiction_id
                    END,
                    home_district_name = CASE
                        WHEN %s THEN EXCLUDED.home_district_name
                        ELSE app.user_profiles.home_district_name
                    END,
                    street_address = CASE
                        WHEN %s THEN EXCLUDED.street_address
                        ELSE app.user_profiles.street_address
                    END,
                    gender = CASE
                        WHEN %s THEN EXCLUDED.gender
                        ELSE app.user_profiles.gender
                    END,
                    updated_at = now()
                RETURNING
                    id,
                    display_name,
                    preferred_language,
                    created_at,
                    updated_at,
                    contact_phone,
                    home_jurisdiction_id,
                    home_locality,
                    home_postal_code,
                    NULL::text AS home_taluka_name,
                    country_code,
                    residency_status,
                    home_state_name,
                    home_district_jurisdiction_id,
                    home_district_name,
                    street_address,
                    gender,
                    email_verified,
                    email_verified_at,
                    phone_verified,
                    phone_verified_at,
                    verified_phone_e164,
                    identity_verification_level,
                    profile_complete,
                    profile_completed_at;
                """,
                (
                    citizen.user_id,
                    payload.display_name,
                    payload.preferred_language,
                    payload.contact_phone if apply_phone else None,
                    payload.home_jurisdiction_id if apply_jurisdiction else None,
                    payload.home_locality if apply_locality else None,
                    payload.home_postal_code if apply_postal else None,
                    eff_country if apply_country else "IN",
                    payload.residency_status if apply_residency else None,
                    (
                        payload.home_state_name
                        if apply_state and payload.home_state_name
                        else (settings.deployment_state_name or "Maharashtra")
                    ),
                    derived_district_id,
                    derived_district_name,
                    payload.street_address if apply_street else None,
                    payload.gender if apply_gender else None,
                    apply_phone,
                    apply_jurisdiction,
                    apply_locality,
                    apply_postal,
                    apply_country,
                    apply_residency,
                    apply_state,
                    (apply_district or derived_district_id is not None),
                    (apply_district or derived_district_name is not None),
                    apply_street,
                    apply_gender,
                ),
            ).fetchone()
            conn.execute("RELEASE SAVEPOINT sp_upsert_ext_profile")
            schema_extended = True
        except (psycopg.errors.UndefinedColumn, psycopg.errors.InsufficientPrivilege):
            conn.execute("ROLLBACK TO SAVEPOINT sp_upsert_ext_profile")
            # Fallback to existing base extended columns (pre-20261228000200 schema)
            try:
                conn.execute("SAVEPOINT sp_upsert_base_profile")
                row = conn.execute(
                    """
                    INSERT INTO app.user_profiles (
                        id,
                        display_name,
                        preferred_language,
                        contact_phone,
                        home_jurisdiction_id,
                        home_locality,
                        home_postal_code
                    )
                    VALUES (%s, %s, %s, %s, %s, %s, %s)
                    ON CONFLICT (id) DO UPDATE
                    SET display_name = EXCLUDED.display_name,
                        preferred_language = EXCLUDED.preferred_language,
                        contact_phone = CASE
                            WHEN %s THEN EXCLUDED.contact_phone
                            ELSE app.user_profiles.contact_phone
                        END,
                        home_jurisdiction_id = CASE
                            WHEN %s THEN EXCLUDED.home_jurisdiction_id
                            ELSE app.user_profiles.home_jurisdiction_id
                        END,
                        home_locality = CASE
                            WHEN %s THEN EXCLUDED.home_locality
                            ELSE app.user_profiles.home_locality
                        END,
                        home_postal_code = CASE
                            WHEN %s THEN EXCLUDED.home_postal_code
                            ELSE app.user_profiles.home_postal_code
                        END,
                        updated_at = now()
                    RETURNING
                        id,
                        display_name,
                        preferred_language,
                        created_at,
                        updated_at,
                        contact_phone,
                        home_jurisdiction_id,
                        home_locality,
                        home_postal_code;
                    """,
                    (
                        citizen.user_id,
                        payload.display_name,
                        payload.preferred_language,
                        payload.contact_phone if apply_phone else None,
                        payload.home_jurisdiction_id if apply_jurisdiction else None,
                        payload.home_locality if apply_locality else None,
                        payload.home_postal_code if apply_postal else None,
                        apply_phone,
                        apply_jurisdiction,
                        apply_locality,
                        apply_postal,
                    ),
                ).fetchone()
                conn.execute("RELEASE SAVEPOINT sp_upsert_base_profile")
            except (psycopg.errors.UndefinedColumn, psycopg.errors.InsufficientPrivilege) as exc:
                conn.execute("ROLLBACK TO SAVEPOINT sp_upsert_base_profile")
                if writes_extended_values:
                    raise HTTPException(
                        status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
                        detail=(
                            "Database schema for extended citizen profile fields is not available."
                        ),
                    ) from exc
                row = conn.execute(
                    """
                    INSERT INTO app.user_profiles (id, display_name, preferred_language)
                    VALUES (%s, %s, %s)
                    ON CONFLICT (id) DO UPDATE
                    SET display_name = EXCLUDED.display_name,
                        preferred_language = EXCLUDED.preferred_language,
                        updated_at = now()
                    RETURNING id, display_name, preferred_language, created_at, updated_at;
                    """,
                    (citizen.user_id, payload.display_name, payload.preferred_language),
                ).fetchone()

        if home_taluka_name is None and row is not None and len(row) > 6 and row[6] is not None:
            jur_lookup = conn.execute(
                """
                SELECT t.name, d.name
                FROM app.jurisdictions t
                LEFT JOIN app.jurisdictions d
                    ON d.id = t.parent_jurisdiction_id AND d.jurisdiction_level = 'DISTRICT'
                WHERE t.id = %s;
                """,
                (row[6],),
            ).fetchone()
            if jur_lookup is not None:
                home_taluka_name = str(jur_lookup[0])
                if derived_district_name is None and jur_lookup[1] is not None:
                    derived_district_name = str(jur_lookup[1])

        assert row is not None
        record_audit_event(
            conn,
            AuditEventInput(
                grievance_id=None,
                actor_user_id=citizen.user_id,
                actor_kind="citizen",
                action="CITIZEN_PROFILE_UPDATED",
                target_table="app.user_profiles",
                target_id=str(citizen.user_id),
                outcome="SUCCEEDED",
                safe_metadata={
                    "preferred_language": payload.preferred_language,
                    "has_contact_phone": bool(row[5]) if len(row) > 5 else False,
                    "has_home_jurisdiction": bool(row[6]) if len(row) > 6 else False,
                },
            ),
            allow_unprovisioned_fallback=True,
        )

    return _build_citizen_profile_response(
        citizen,
        row,
        settings,
        home_taluka_name=home_taluka_name,
        home_district_name=derived_district_name,
        schema_extended=schema_extended,
    )


def assert_citizen_submission_eligible(
    conn: object,
    citizen_user_id: uuid.UUID,
    settings: Settings | None = None,
) -> None:
    """Enforce server-side profile completeness & staged phone verification before intake.

    Applies automatically whenever the extended profile migration (`profile_complete`
    column on `app.user_profiles`) is present. Legacy pre-migration schemas without the
    column remain compatible until migration review/deployment completes.
    """
    from app.core.config import get_settings

    cfg = settings or get_settings()
    try:
        conn.execute("SAVEPOINT sp_assert_profile_ext")  # type: ignore[attr-defined]
        row = conn.execute(  # type: ignore[attr-defined]
            """
            SELECT
                p.display_name,
                p.email_verified,
                p.phone_verified,
                p.verified_phone_e164,
                p.contact_phone,
                p.country_code,
                p.home_state_name,
                p.home_district_name,
                p.home_district_jurisdiction_id,
                p.home_jurisdiction_id,
                p.home_locality,
                p.home_postal_code,
                p.profile_complete,
                p.created_at
            FROM app.user_profiles p
            WHERE p.id = %s;
            """,
            (citizen_user_id,),
        ).fetchone()
        conn.execute("RELEASE SAVEPOINT sp_assert_profile_ext")  # type: ignore[attr-defined]
    except psycopg.errors.UndefinedColumn:
        conn.execute("ROLLBACK TO SAVEPOINT sp_assert_profile_ext")  # type: ignore[attr-defined]
        return

    require_phone = is_phone_verification_required_for_user(
        cfg, profile_created_at=row[13] if row is not None and len(row) > 13 else None
    )

    if row is None:
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail={
                "code": "PROFILE_INCOMPLETE",
                "message": "Please complete your citizen profile before submitting a grievance.",
                "missing_requirements": [
                    "full_name",
                    "email_verification",
                    "contact_phone",
                    "home_district",
                    "home_taluka",
                    "home_locality",
                    "home_postal_code",
                    *(["phone_verification"] if require_phone else []),
                ],
                "phone_verification_policy": cfg.citizen_phone_verification_policy,
            },
        )

    _fields_ok, is_complete, eligible, missing = evaluate_profile_completion(
        display_name=row[0],
        email_verified=bool(row[1]),
        phone_verified=bool(row[2]),
        verified_phone_e164=row[3],
        contact_phone=row[4],
        country_code=str(row[5] or "IN"),
        home_state_name=row[6],
        home_district_name=row[7],
        home_district_jurisdiction_id=row[8],
        home_jurisdiction_id=row[9],
        home_locality=row[10],
        home_postal_code=row[11],
        require_phone_verification=require_phone,
    )
    if not (is_complete and bool(row[12])):
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail={
                "code": "PROFILE_INCOMPLETE",
                "message": (
                    "Please complete your citizen profile details and confirm your email before "
                    "submitting a new grievance. You can continue tracking existing grievances."
                ),
                "missing_requirements": [m for m in missing if m != "phone_verification"],
                "phone_verification_policy": cfg.citizen_phone_verification_policy,
            },
        )
    if not eligible:
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail={
                "code": "PHONE_VERIFICATION_REQUIRED",
                "message": (
                    "Mobile OTP verification is required for your account under the current "
                    "enrollment policy before submitting a new grievance."
                ),
                "missing_requirements": ["phone_verification"],
                "phone_verification_policy": cfg.citizen_phone_verification_policy,
            },
        )


def list_categories(
    citizen: AuthenticatedCitizen,
    settings: Settings,
) -> list[CategoryMasterItem]:
    """Load approved categories and read-only department mappings from PostgreSQL."""
    with open_rls_transaction(citizen.user_id, settings=settings) as conn:
        try:
            conn.execute("SAVEPOINT sp_list_cats_v4")
            rows = conn.execute(
                """
                SELECT
                    cm.category_id,
                    cm.category_name,
                    cm.subcategory,
                    d.id,
                    d.source_department_id,
                    d.department_name,
                    cm.sla_days,
                    cm.default_priority,
                    cm.sensitive,
                    cm.identity_hiding,
                    cm.required_fields,
                    cm.evidence_mode,
                    cm.escalation_supervisor_hours,
                    cm.escalation_senior_hours,
                    cm.policy_version
                FROM app.category_master cm
                JOIN app.departments d ON d.id = cm.responsible_department_id
                ORDER BY cm.category_id ASC;
                """
            ).fetchall()
            conn.execute("RELEASE SAVEPOINT sp_list_cats_v4")
            return [
                CategoryMasterItem(
                    category_id=r[0],
                    category_name=r[1],
                    subcategory=r[2],
                    responsible_department_id=r[3],
                    responsible_department_code=r[4],
                    responsible_department_name=r[5],
                    sla_days=r[6],
                    default_priority=r[7],
                    sensitive=r[8],
                    identity_hiding=r[9],
                    required_fields=[str(x) for x in (r[10] or [])],
                    evidence_mode=r[11],
                    escalation_supervisor_hours=int(r[12]) if r[12] else 24,
                    escalation_senior_hours=int(r[13]) if r[13] else 12,
                    policy_version=str(r[14] or "V1"),
                )
                for r in rows
            ]
        except Exception:
            try:
                conn.execute("ROLLBACK TO SAVEPOINT sp_list_cats_v4")
            except Exception:
                pass
            rows = conn.execute(
                """
                SELECT
                    cm.category_id,
                    cm.category_name,
                    cm.subcategory,
                    d.id,
                    d.source_department_id,
                    d.department_name,
                    cm.sla_days,
                    cm.default_priority,
                    cm.sensitive,
                    cm.identity_hiding
                FROM app.category_master cm
                JOIN app.departments d ON d.id = cm.responsible_department_id
                ORDER BY cm.category_id ASC;
                """
            ).fetchall()
            return [
                CategoryMasterItem(
                    category_id=r[0],
                    category_name=r[1],
                    subcategory=r[2],
                    responsible_department_id=r[3],
                    responsible_department_code=r[4],
                    responsible_department_name=r[5],
                    sla_days=r[6],
                    default_priority=r[7],
                    sensitive=r[8],
                    identity_hiding=r[9],
                )
                for r in rows
            ]


def list_policy_intake_fields(
    citizen: AuthenticatedCitizen,
    settings: Settings,
) -> list[PolicyIntakeFieldItem]:
    """Load structured intake question schemas from active `app.policy_intake_fields`."""
    with open_rls_transaction(citizen.user_id, settings=settings) as conn:
        try:
            conn.execute("SAVEPOINT sp_policy_fields")
            rows = conn.execute(
                """
                SELECT field_id, prompt, field_type, constraint_spec, policy_version
                FROM app.policy_intake_fields
                ORDER BY field_id ASC;
                """
            ).fetchall()
            conn.execute("RELEASE SAVEPOINT sp_policy_fields")
        except Exception:
            try:
                conn.execute("ROLLBACK TO SAVEPOINT sp_policy_fields")
            except Exception:
                pass
            return []
    return [
        PolicyIntakeFieldItem(
            field_id=str(r[0]),
            prompt=str(r[1]),
            field_type=r[2],
            constraint_spec=str(r[3] or ""),
            policy_version=str(r[4] or "V1"),
        )
        for r in rows
    ]


def list_district_jurisdictions(
    citizen: AuthenticatedCitizen,
    settings: Settings,
) -> list[JurisdictionItem]:
    """Load approved DISTRICT-level jurisdictions from PostgreSQL."""
    with open_rls_transaction(citizen.user_id, settings=settings) as conn:
        rows = conn.execute(
            """
            SELECT id, jurisdiction_code, name, jurisdiction_level, parent_jurisdiction_id,
                   state_code
            FROM app.jurisdictions
            WHERE jurisdiction_level = 'DISTRICT'
            ORDER BY name ASC;
            """
        ).fetchall()

    items = [
        JurisdictionItem(
            id=r[0],
            jurisdiction_code=r[1],
            name=r[2],
            jurisdiction_level=r[3],
            parent_jurisdiction_id=r[4],
            state_code=r[5],
        )
        for r in rows
    ]
    if settings.hackfusion_strict_profile:
        items = [it for it in items if it.name.strip().lower() == "nanded"]
    return items


def list_taluka_jurisdictions(
    citizen: AuthenticatedCitizen,
    settings: Settings,
) -> list[JurisdictionItem]:
    """Load approved TALUKA-level jurisdictions from PostgreSQL with derived district metadata."""
    with open_rls_transaction(citizen.user_id, settings=settings) as conn:
        rows = conn.execute(
            """
            SELECT t.id, t.jurisdiction_code, t.name, t.jurisdiction_level,
                   t.parent_jurisdiction_id, d.name AS district_name, t.state_code
            FROM app.jurisdictions t
            LEFT JOIN app.jurisdictions d
                ON d.id = t.parent_jurisdiction_id AND d.jurisdiction_level = 'DISTRICT'
            WHERE t.jurisdiction_level = 'TALUKA'
            ORDER BY t.name ASC;
            """
        ).fetchall()

    from app.services.canonical_catalog_service import is_canonical_nanded_taluka

    items = [
        JurisdictionItem(
            id=r[0],
            jurisdiction_code=r[1],
            name=r[2],
            jurisdiction_level=r[3],
            parent_jurisdiction_id=r[4],
            district_name=r[5],
            state_code=r[6],
        )
        for r in rows
    ]
    if settings.hackfusion_strict_profile:
        items = [it for it in items if is_canonical_nanded_taluka(it.name)]
    return items


def create_manual_grievance(
    citizen: AuthenticatedCitizen,
    payload: CreateGrievanceRequest,
    settings: Settings,
) -> GrievanceDetailResponse:
    """Create grievance, private details, locality record, and initial status atomically."""
    detail, _created = create_manual_grievance_idempotent(
        citizen,
        payload,
        settings,
        conn_factory=open_rls_transaction,
    )
    return detail


def list_citizen_grievances(
    citizen: AuthenticatedCitizen,
    status_filter: GrievanceFilterGroup,
    settings: Settings,
) -> GrievanceListResponse:
    """List grievances belonging only to the signed-in citizen with live database counts."""
    with open_rls_transaction(citizen.user_id, settings=settings) as conn:
        rows = conn.execute(
            """
            SELECT
                g.id,
                g.tracking_ref,
                g.title,
                g.category_id,
                cm.category_name,
                cm.subcategory,
                d.department_name,
                COALESCE(g.broad_taluka, j.name, '') AS taluka_name,
                COALESCE(g.broad_locality, '') AS locality,
                g.status,
                g.is_sensitive,
                cm.sla_days,
                g.sla_due_at,
                g.created_at,
                g.updated_at
            FROM app.grievances g
            JOIN app.category_master cm ON cm.category_id = g.category_id
            JOIN app.departments d ON d.id = g.department_id
            LEFT JOIN app.jurisdictions j ON j.id = g.jurisdiction_id
            WHERE g.citizen_user_id = %s
            ORDER BY g.created_at DESC;
            """,
            (citizen.user_id,),
        ).fetchall()

    counts_map = {"under_review": 0, "in_progress": 0, "resolved": 0, "closed": 0}
    all_items: list[GrievanceListItem] = []

    for r in rows:
        canonical = str(r[9])
        group = status_to_filter_group(canonical)
        counts_map[group] += 1
        item = GrievanceListItem(
            id=r[0],
            tracking_ref=r[1],
            title=r[2],
            category_id=r[3],
            category_name=r[4],
            subcategory=r[5],
            department_name=r[6],
            taluka_name=r[7],
            locality=r[8],
            canonical_status=canonical,
            status_label=status_to_label(canonical),
            status_group=group,
            is_sensitive=r[10],
            sla_days=r[11],
            sla_due_at=r[12],
            created_at=r[13],
            updated_at=r[14],
        )
        if status_filter == "all" or item.status_group == status_filter:
            all_items.append(item)

    return GrievanceListResponse(
        counts=GrievanceSummaryCounts(
            total=len(rows),
            under_review=counts_map["under_review"],
            in_progress=counts_map["in_progress"],
            resolved=counts_map["resolved"],
            closed=counts_map["closed"],
        ),
        items=all_items,
    )


def get_citizen_grievance_detail(
    citizen: AuthenticatedCitizen,
    ref_or_id: str,
    settings: Settings,
) -> GrievanceDetailResponse:
    """Fetch a single citizen-owned grievance by UUID or tracking_ref with status history."""
    lookup = ref_or_id.strip()
    try:
        parsed_uuid: uuid.UUID | None = uuid.UUID(lookup)
    except ValueError:
        parsed_uuid = None

    with open_rls_transaction(citizen.user_id, settings=settings) as conn:
        if parsed_uuid is not None:
            try:
                row = conn.execute(
                    """
                    SELECT
                        g.id,
                        g.tracking_ref,
                        g.title,
                        COALESCE(pd.raw_complaint_text, g.public_summary) AS full_description,
                        g.category_id,
                        cm.category_name,
                        cm.subcategory,
                        d.department_name,
                        COALESCE(g.broad_taluka, j.name, '') AS taluka_name,
                        COALESCE(g.broad_locality, '') AS locality,
                        g.status,
                        g.priority,
                        g.is_sensitive,
                        g.identity_hiding,
                        cm.sla_days,
                        g.sla_due_at,
                        g.created_at,
                        g.updated_at,
                        g.incident_date,
                        g.incident_duration,
                        g.reference_number,
                        g.desired_outcome
                    FROM app.grievances g
                    JOIN app.category_master cm ON cm.category_id = g.category_id
                    JOIN app.departments d ON d.id = g.department_id
                    LEFT JOIN app.jurisdictions j ON j.id = g.jurisdiction_id
                    LEFT JOIN app.grievance_private_details pd ON pd.grievance_id = g.id
                    WHERE g.id = %s AND g.citizen_user_id = %s;
                    """,
                    (parsed_uuid, citizen.user_id),
                ).fetchone()
            except psycopg.errors.UndefinedColumn:
                row = conn.execute(
                    """
                    SELECT
                        g.id,
                        g.tracking_ref,
                        g.title,
                        COALESCE(pd.raw_complaint_text, g.public_summary) AS full_description,
                        g.category_id,
                        cm.category_name,
                        cm.subcategory,
                        d.department_name,
                        COALESCE(g.broad_taluka, j.name, '') AS taluka_name,
                        COALESCE(g.broad_locality, '') AS locality,
                        g.status,
                        g.priority,
                        g.is_sensitive,
                        g.identity_hiding,
                        cm.sla_days,
                        g.sla_due_at,
                        g.created_at,
                        g.updated_at
                    FROM app.grievances g
                    JOIN app.category_master cm ON cm.category_id = g.category_id
                    JOIN app.departments d ON d.id = g.department_id
                    LEFT JOIN app.jurisdictions j ON j.id = g.jurisdiction_id
                    LEFT JOIN app.grievance_private_details pd ON pd.grievance_id = g.id
                    WHERE g.id = %s AND g.citizen_user_id = %s;
                    """,
                    (parsed_uuid, citizen.user_id),
                ).fetchone()
        else:
            try:
                row = conn.execute(
                    """
                    SELECT
                        g.id,
                        g.tracking_ref,
                        g.title,
                        COALESCE(pd.raw_complaint_text, g.public_summary) AS full_description,
                        g.category_id,
                        cm.category_name,
                        cm.subcategory,
                        d.department_name,
                        COALESCE(g.broad_taluka, j.name, '') AS taluka_name,
                        COALESCE(g.broad_locality, '') AS locality,
                        g.status,
                        g.priority,
                        g.is_sensitive,
                        g.identity_hiding,
                        cm.sla_days,
                        g.sla_due_at,
                        g.created_at,
                        g.updated_at,
                        g.incident_date,
                        g.incident_duration,
                        g.reference_number,
                        g.desired_outcome
                    FROM app.grievances g
                    JOIN app.category_master cm ON cm.category_id = g.category_id
                    JOIN app.departments d ON d.id = g.department_id
                    LEFT JOIN app.jurisdictions j ON j.id = g.jurisdiction_id
                    LEFT JOIN app.grievance_private_details pd ON pd.grievance_id = g.id
                    WHERE g.tracking_ref = %s AND g.citizen_user_id = %s;
                    """,
                    (lookup, citizen.user_id),
                ).fetchone()
            except psycopg.errors.UndefinedColumn:
                row = conn.execute(
                    """
                    SELECT
                        g.id,
                        g.tracking_ref,
                        g.title,
                        COALESCE(pd.raw_complaint_text, g.public_summary) AS full_description,
                        g.category_id,
                        cm.category_name,
                        cm.subcategory,
                        d.department_name,
                        COALESCE(g.broad_taluka, j.name, '') AS taluka_name,
                        COALESCE(g.broad_locality, '') AS locality,
                        g.status,
                        g.priority,
                        g.is_sensitive,
                        g.identity_hiding,
                        cm.sla_days,
                        g.sla_due_at,
                        g.created_at,
                        g.updated_at
                    FROM app.grievances g
                    JOIN app.category_master cm ON cm.category_id = g.category_id
                    JOIN app.departments d ON d.id = g.department_id
                    LEFT JOIN app.jurisdictions j ON j.id = g.jurisdiction_id
                    LEFT JOIN app.grievance_private_details pd ON pd.grievance_id = g.id
                    WHERE g.tracking_ref = %s AND g.citizen_user_id = %s;
                    """,
                    (lookup, citizen.user_id),
                ).fetchone()

        if row is None:
            raise HTTPException(
                status_code=status.HTTP_404_NOT_FOUND,
                detail="Grievance not found.",
            )

        grievance_id = row[0]
        hist_rows = conn.execute(
            """
            SELECT id, from_status, to_status, actor_kind, reason_code, safe_note, created_at
            FROM app.grievance_status_history
            WHERE grievance_id = %s
            ORDER BY created_at ASC;
            """,
            (grievance_id,),
        ).fetchall()

        attachment_rows = conn.execute(
            """
            SELECT
                id,
                grievance_id,
                original_filename,
                COALESCE(verified_mime_type, declared_mime_type),
                file_size_bytes,
                sha256,
                scan_status,
                visibility,
                created_at
            FROM app.grievance_attachments
            WHERE grievance_id = %s AND deleted_at IS NULL
            ORDER BY created_at ASC;
            """,
            (grievance_id,),
        ).fetchall()

        loc_row = conn.execute(
            """
            SELECT
                location_source,
                CASE
                    WHEN exact_point IS NOT NULL
                        THEN extensions.ST_Y(exact_point::extensions.geometry)
                    ELSE NULL
                END AS latitude,
                CASE
                    WHEN exact_point IS NOT NULL
                        THEN extensions.ST_X(exact_point::extensions.geometry)
                    ELSE NULL
                END AS longitude,
                accuracy_metres,
                captured_at,
                confirmed_by_citizen_at
            FROM app.grievance_locations
            WHERE grievance_id = %s;
            """,
            (grievance_id,),
        ).fetchone()

    location_detail = (
        GrievanceLocationDetail(
            location_source=loc_row[0],
            latitude=round(float(loc_row[1]), 6) if loc_row[1] is not None else None,
            longitude=round(float(loc_row[2]), 6) if loc_row[2] is not None else None,
            accuracy_metres=loc_row[3],
            captured_at=loc_row[4],
            confirmed_by_citizen_at=loc_row[5],
        )
        if loc_row is not None
        else None
    )

    return GrievanceDetailResponse(
        id=row[0],
        tracking_ref=row[1],
        title=row[2],
        description=row[3],
        category_id=row[4],
        category_name=row[5],
        subcategory=row[6],
        department_name=row[7],
        taluka_name=row[8],
        locality=row[9],
        canonical_status=row[10],
        status_label=status_to_label(row[10]),
        priority=row[11],
        is_sensitive=row[12],
        identity_hiding=row[13],
        sla_days=row[14],
        sla_due_at=row[15],
        created_at=row[16],
        updated_at=row[17],
        status_history=[
            GrievanceStatusHistoryItem(
                id=h[0],
                from_status=h[1],
                to_status=h[2],
                to_status_label=status_to_label(h[2]),
                actor_kind=h[3],
                reason_code=h[4],
                safe_note=h[5],
                created_at=h[6],
            )
            for h in hist_rows
        ],
        attachments=[
            GrievanceAttachmentItem(
                id=a[0],
                grievance_id=a[1],
                original_filename=a[2],
                verified_mime_type=str(a[3]),
                file_size_bytes=int(a[4]),
                sha256=a[5],
                scan_status=a[6],
                visibility=a[7],
                exif_stripped=str(a[3]).startswith("image/"),
                created_at=a[8],
            )
            for a in attachment_rows
        ],
        location=location_detail,
        incident_date=row[18] if len(row) > 18 else None,
        incident_duration=row[19] if len(row) > 19 else None,
        reference_number=row[20] if len(row) > 20 else None,
        desired_outcome=row[21] if len(row) > 21 else None,
    )


def get_citizen_map_layers(
    citizen: AuthenticatedCitizen,
    settings: Settings,
) -> CitizenMapLayersResponse:
    return _geo_get_citizen_map_layers(citizen, settings, open_rls_tx=open_rls_transaction)


def get_citizen_heatmap(
    citizen: AuthenticatedCitizen,
    settings: Settings,
    category_id: str | None = None,
    zoom: int | None = None,
) -> CitizenHeatmapResponse:
    return _geo_get_citizen_heatmap(
        citizen,
        settings,
        category_id=category_id,
        zoom=zoom,
        open_rls_tx=open_rls_transaction,
    )


def search_citizen_grievances_within_radius(
    citizen: AuthenticatedCitizen,
    settings: Settings,
    *,
    latitude: float,
    longitude: float,
    radius_metres: int = 1000,
    page: int = 1,
    page_size: int = 20,
) -> RadiusSearchResponse:
    return _geo_search_radius(
        citizen,
        settings,
        latitude=latitude,
        longitude=longitude,
        radius_metres=radius_metres,
        page=page,
        page_size=page_size,
        open_rls_tx=open_rls_transaction,
    )


def search_citizen_grievances_within_area(
    citizen: AuthenticatedCitizen,
    settings: Settings,
    payload: AreaSearchRequest,
) -> AreaSearchResponse:
    return _geo_search_area(citizen, settings, payload, open_rls_tx=open_rls_transaction)
