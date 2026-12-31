"""Authorised, owner-scoped read-only personal grievance tools (A03)."""

from __future__ import annotations

from collections import Counter
from datetime import UTC, date, datetime
from typing import Any, Protocol
from zoneinfo import ZoneInfo

from fastapi import HTTPException

from app.core.auth import AuthenticatedCitizen
from app.core.config import Settings, get_settings
from app.core.database import open_rls_transaction
from app.features.ai_support.errors import SupportErrorCode, SupportRuntimeError
from app.features.ai_support.response_validation import (
    _to_ist_date,
    detect_query_facets,
    format_authoritative_date,
    localize_status_label,
    summarize_unanswered_facets,
)
from app.features.ai_support.schemas import SupportedLocale
from app.features.ai_support.tool_validation import (
    PersonalGrievanceLookupInput,
    normalize_tracking_ref,
)
from app.schemas.citizen import CANONICAL_STATUS_LABELS
from app.services import citizen_service

_IST_TZ = ZoneInfo("Asia/Kolkata")

_CITIZEN_VISIBLE_LIST_FIELDS = (
    "tracking_ref",
    "title",
    "category_name",
    "subcategory",
    "department_name",
    "taluka_name",
    "locality",
    "canonical_status",
    "status_label",
    "status_group",
    "sla_days",
    "sla_due_at",
    "created_at",
    "updated_at",
)


class PersonalGrievanceGateway(Protocol):
    """Abstraction over authorised citizen grievance APIs / RLS transactions."""

    def list_grievances(
        self,
        citizen: AuthenticatedCitizen,
        *,
        status_filter: str = "all",
    ) -> list[dict[str, Any]]:
        """Return citizen-owned grievance summaries."""

    def get_grievance_detail(
        self,
        citizen: AuthenticatedCitizen,
        tracking_ref: str,
    ) -> dict[str, Any] | None:
        """Return citizen-owned grievance detail (never officer internal notes or exact GPS)."""

    def list_notifications(
        self,
        citizen: AuthenticatedCitizen,
        *,
        limit: int = 10,
    ) -> list[dict[str, Any]]:
        """Return citizen-owned notifications."""


def _iso_or_none(val: Any) -> str | None:
    if val is None:
        return None
    if isinstance(val, datetime):
        return val.isoformat()
    return str(val)


def _sanitize_list_item(item: Any) -> dict[str, Any]:
    """Project only explicitly allow-listed citizen-visible fields."""
    if isinstance(item, dict):
        src = item
    else:
        src = {k: getattr(item, k, None) for k in _CITIZEN_VISIBLE_LIST_FIELDS}
    return {
        "tracking_ref": src.get("tracking_ref"),
        "title": src.get("title"),
        "category_name": src.get("category_name"),
        "subcategory": src.get("subcategory"),
        "department_name": src.get("department_name"),
        "taluka_name": src.get("taluka_name"),
        "locality": src.get("locality"),
        "canonical_status": src.get("canonical_status"),
        "status_label": src.get("status_label"),
        "status_group": src.get("status_group"),
        "sla_days": src.get("sla_days"),
        "sla_due_at": _iso_or_none(src.get("sla_due_at")),
        "created_at": _iso_or_none(src.get("created_at")),
        "updated_at": _iso_or_none(src.get("updated_at")),
    }


def _sanitize_detail_item(detail: Any) -> dict[str, Any]:
    """Project allow-listed detail fields idempotently; exclude internal notes and GPS."""
    if isinstance(detail, dict):
        src = detail
        # Idempotent re-sanitization: never wipe already-sanitized status history/clarifications.
        if "permitted_status_history" in src and "status_history" not in src:
            existing_hist = list(src.get("permitted_status_history") or [])
            existing_clar = list(
                src.get("pending_clarification_requests")
                or [r for r in existing_hist if r.get("to_status") == "NEEDS_CLARIFICATION"]
            )
            latest_upd = src.get("latest_citizen_update") or (
                existing_hist[-1] if existing_hist else None
            )
            return {
                **_sanitize_list_item(src),
                "latest_citizen_update": latest_upd,
                "pending_clarification_requests": existing_clar,
                "permitted_status_history": existing_hist,
            }
        history_raw = src.get("status_history") or []
    else:
        src = {
            k: getattr(detail, k, None)
            for k in (
                "tracking_ref",
                "title",
                "category_name",
                "subcategory",
                "department_name",
                "taluka_name",
                "locality",
                "canonical_status",
                "status_label",
                "sla_days",
                "sla_due_at",
                "created_at",
                "updated_at",
            )
        }
        history_raw = getattr(detail, "status_history", []) or []

    permitted_history: list[dict[str, Any]] = []
    pending_clarifications: list[dict[str, Any]] = []
    for entry in history_raw:
        e = entry if isinstance(entry, dict) else entry.model_dump(mode="json")
        to_status = e.get("to_status") or e.get("canonical_status")
        note = e.get("citizen_note") or e.get("safe_note") or e.get("note") or e.get("reason")
        changed_at = _iso_or_none(e.get("changed_at") or e.get("created_at"))
        row = {
            "to_status": to_status,
            "changed_at": changed_at,
            "citizen_visible_note": note,
        }
        permitted_history.append(row)
        if to_status == "NEEDS_CLARIFICATION":
            pending_clarifications.append(row)

    latest_update = permitted_history[-1] if permitted_history else None
    return {
        **_sanitize_list_item(src),
        "latest_citizen_update": latest_update,
        "pending_clarification_requests": pending_clarifications,
        "permitted_status_history": permitted_history,
    }


class CitizenServicePersonalGrievanceGateway:
    """Production gateway delegating to existing RLS-enforced citizen_service & DB."""

    def __init__(self, settings: Settings | None = None) -> None:
        self._settings = settings or get_settings()

    def list_grievances(
        self,
        citizen: AuthenticatedCitizen,
        *,
        status_filter: str = "all",
    ) -> list[dict[str, Any]]:
        resp = citizen_service.list_citizen_grievances(
            citizen,
            status_filter=status_filter,  # type: ignore[arg-type]
            settings=self._settings,
        )
        return [_sanitize_list_item(item) for item in resp.items]

    def get_grievance_detail(
        self,
        citizen: AuthenticatedCitizen,
        tracking_ref: str,
    ) -> dict[str, Any] | None:
        try:
            detail = citizen_service.get_citizen_grievance_detail(
                citizen,
                tracking_ref,
                self._settings,
            )
        except HTTPException as exc:
            if exc.status_code in {403, 404}:
                return None
            raise
        return _sanitize_detail_item(detail)

    def list_notifications(
        self,
        citizen: AuthenticatedCitizen,
        *,
        limit: int = 10,
    ) -> list[dict[str, Any]]:
        if not self._settings.database_url:
            return []
        try:
            with open_rls_transaction(citizen.user_id, self._settings) as conn:
                with conn.cursor() as cur:
                    cur.execute(
                        """
                        SELECT id, grievance_id, title, body, is_read, created_at
                        FROM app.notifications
                        WHERE user_id = %s
                        ORDER BY created_at DESC
                        LIMIT %s
                        """,
                        (str(citizen.user_id), limit),
                    )
                    rows = cur.fetchall()
            return [
                {
                    "notification_id": str(r[0]),
                    "title": r[2],
                    "body": r[3],
                    "is_read": bool(r[4]),
                    "created_at": _iso_or_none(r[5]),
                }
                for r in rows
            ]
        except Exception:
            return []

    def get_resolution_evidence_batch(
        self,
        citizen: AuthenticatedCitizen,
        tracking_refs: list[str],
    ) -> dict[str, dict[str, Any]]:
        """Batch-fetch authoritative resolution proof across ALL matching tracking_refs.

        Uses app.grievance_resolution_attempts & app.grievance_lifecycle_evidence with
        evidence_purpose='RESOLUTION_EVIDENCE', upload_state='FINALIZED', deleted_at IS NULL,
        strictly excluding citizen original uploads and dispute counter-evidence.
        """
        clean_refs = [r.strip() for r in tracking_refs if r and r.strip()]
        if not clean_refs or not self._settings.database_url:
            return {}
        from app.services.lifecycle_evidence_service import lifecycle_tables_available

        with open_rls_transaction(citizen.user_id, self._settings) as conn:
            if not lifecycle_tables_available(conn):
                return {
                    ref: {
                        "tracking_ref": ref,
                        "resolution_evidence_count": 0,
                        "resolution_evidence_types": [],
                        "resolution_note_present": False,
                        "is_disputed": False,
                        "evidence_lookup_status": "unavailable",
                    }
                    for ref in clean_refs
                }
            rows = conn.execute(
                """
                WITH latest_attempts AS (
                    SELECT DISTINCT ON (g.tracking_ref)
                        g.id AS grievance_id,
                        g.tracking_ref,
                        a.id AS attempt_id,
                        a.resolution_note,
                        a.decision_status
                    FROM app.grievances g
                    LEFT JOIN app.grievance_resolution_attempts a
                        ON a.grievance_id = g.id
                       AND a.decision_status = 'APPROVED'
                    WHERE g.citizen_user_id = %s
                      AND g.tracking_ref = ANY(%s::text[])
                    ORDER BY g.tracking_ref, a.created_at DESC NULLS LAST
                )
                SELECT
                    la.tracking_ref,
                    COUNT(le.id) AS ev_count,
                    COALESCE(
                        ARRAY_AGG(DISTINCT le.mime_type) FILTER (WHERE le.id IS NOT NULL),
                        ARRAY[]::text[]
                    ) AS mime_types,
                    COALESCE(length(trim(COALESCE(la.resolution_note, ''))) > 0, false),
                    EXISTS (
                        SELECT 1 FROM app.grievance_disputes d
                        WHERE d.grievance_id = la.grievance_id
                          AND d.review_status IN ('PENDING', 'UNDER_REVIEW')
                    ) AS is_disputed
                FROM latest_attempts la
                LEFT JOIN app.grievance_lifecycle_evidence le
                    ON le.grievance_id = la.grievance_id
                   AND (la.attempt_id IS NULL OR le.resolution_attempt_id = la.attempt_id)
                   AND le.evidence_purpose = 'RESOLUTION_EVIDENCE'
                   AND le.upload_state = 'FINALIZED'
                   AND le.deleted_at IS NULL
                GROUP BY la.tracking_ref, la.resolution_note, la.grievance_id;
                """,
                (citizen.user_id, clean_refs),
            ).fetchall()

        out: dict[str, dict[str, Any]] = {}
        for ref, ev_count, mimes, has_note, is_disputed in rows:
            types: list[str] = []
            for mime in mimes or []:
                m = str(mime or "").lower()
                kind = (
                    "video" if m.startswith("video/") else ("document" if "pdf" in m else "photo")
                )
                if kind not in types:
                    types.append(kind)
            out[str(ref)] = {
                "tracking_ref": str(ref),
                "resolution_evidence_count": int(ev_count or 0),
                "resolution_evidence_types": types,
                "resolution_note_present": bool(has_note),
                "is_disputed": bool(is_disputed),
                "evidence_lookup_status": "checked",
            }
        return out

    def get_resolution_evidence_summary(
        self,
        citizen: AuthenticatedCitizen,
        tracking_ref: str,
    ) -> dict[str, Any]:
        """Single-grievance authoritative resolution proof helper."""
        batch = self.get_resolution_evidence_batch(citizen, [tracking_ref])
        return batch.get(
            tracking_ref,
            {
                "tracking_ref": tracking_ref,
                "resolution_evidence_count": 0,
                "resolution_evidence_types": [],
                "resolution_note_present": False,
                "is_disputed": False,
                "evidence_lookup_status": "unavailable",
            },
        )

    def get_grievance_action_eligibility(
        self,
        citizen: AuthenticatedCitizen,
        tracking_ref: str,
        canonical_status: str,
    ) -> dict[str, Any]:
        """Check real DB-backed action eligibility for one owned grievance (B04)."""
        st = (canonical_status or "").upper()
        has_pending_correction = False
        has_active_dispute = False
        if self._settings.database_url:
            try:
                with open_rls_transaction(citizen.user_id, self._settings) as conn:
                    row = conn.execute(
                        """
                        SELECT
                            EXISTS (
                                SELECT 1 FROM app.grievance_correction_requests c
                                WHERE c.grievance_id = g.id AND c.status = 'PENDING'
                            ),
                            EXISTS (
                                SELECT 1 FROM app.grievance_disputes d
                                WHERE d.grievance_id = g.id
                                  AND d.review_status IN ('PENDING', 'UNDER_REVIEW')
                            )
                        FROM app.grievances g
                        WHERE g.citizen_user_id = %s AND g.tracking_ref = %s
                        LIMIT 1;
                        """,
                        (citizen.user_id, tracking_ref),
                    ).fetchone()
                    if row:
                        has_pending_correction = bool(row[0])
                        has_active_dispute = bool(row[1])
            except Exception:
                pass
        return _derive_action_eligibility(
            st,
            has_pending_correction=has_pending_correction,
            has_active_dispute=has_active_dispute,
        )


def _derive_action_eligibility(
    canonical_status: str,
    *,
    has_pending_correction: bool = False,
    has_active_dispute: bool = False,
) -> dict[str, Any]:
    st = (canonical_status or "").upper()
    return {
        "canonical_status": st,
        "can_edit_draft": st == "DRAFT",
        "can_request_correction": st not in {"DRAFT", "CLOSED"} and not has_pending_correction,
        "has_pending_correction": has_pending_correction,
        "can_add_supplementary_evidence": st != "CLOSED",
        "can_reply_clarification": st == "NEEDS_CLARIFICATION",
        "can_submit_feedback_or_dispute": st in {"RESOLVED", "CLOSED"} and not has_active_dispute,
        "has_active_dispute": has_active_dispute,
        "can_reopen_via_dispute": st in {"RESOLVED", "CLOSED"},
    }


def _parse_iso_date(value: str | None) -> date | None:
    if not value:
        return None
    return _to_ist_date(value)


def execute_personal_grievance_query(
    gateway: PersonalGrievanceGateway,
    citizen: AuthenticatedCitizen,
    args: PersonalGrievanceLookupInput,
    *,
    locale: SupportedLocale = "en",
) -> dict[str, Any]:
    """Execute a validated, owner-scoped read-only personal grievance query."""
    if citizen is None:
        raise SupportRuntimeError(SupportErrorCode.AUTH_REQUIRED, locale=locale)

    if args.lookup_mode == "by_reference":
        if not args.tracking_ref:
            raise SupportRuntimeError(
                SupportErrorCode.TOOL_VALIDATION_FAILED,
                "tracking_ref is required for by_reference lookup.",
                locale=locale,
            )
        canonical_ref = (
            normalize_tracking_ref(args.tracking_ref) or args.tracking_ref.strip().upper()
        )
        try:
            detail = gateway.get_grievance_detail(citizen, canonical_ref)
        except HTTPException as exc:
            if exc.status_code in {403, 404}:
                detail = None
            else:
                return {
                    "lookup_mode": "by_reference",
                    "tracking_ref": canonical_ref,
                    "lookup_status": "unavailable",
                    "found": False,
                    "total_matching": 0,
                    "resolved_count": 0,
                    "closed_count": 0,
                    "reopened_count": 0,
                    "resolution_proof_summary": {
                        "evidence_lookup_status": "unavailable",
                        "total_resolved_or_closed": 0,
                        "verified_count": 0,
                        "unverifiable_count": 0,
                        "with_resolution_evidence": 0,
                        "without_resolution_evidence": 0,
                        "partial_coverage": False,
                        "citizen_original_attachments_excluded": True,
                        "per_case": [],
                    },
                    "action_eligibility": None,
                    "grievances": [],
                    "notifications": [],
                }
        except Exception:
            return {
                "lookup_mode": "by_reference",
                "tracking_ref": canonical_ref,
                "lookup_status": "unavailable",
                "found": False,
                "total_matching": 0,
                "resolved_count": 0,
                "closed_count": 0,
                "reopened_count": 0,
                "resolution_proof_summary": {
                    "evidence_lookup_status": "unavailable",
                    "total_resolved_or_closed": 0,
                    "verified_count": 0,
                    "unverifiable_count": 0,
                    "with_resolution_evidence": 0,
                    "without_resolution_evidence": 0,
                    "partial_coverage": False,
                    "citizen_original_attachments_excluded": True,
                    "per_case": [],
                },
                "action_eligibility": None,
                "grievances": [],
                "notifications": [],
            }
        sanitized_detail = _sanitize_detail_item(detail) if detail is not None else None
        proof_summary = _build_proof_summary(
            gateway, citizen, [sanitized_detail] if sanitized_detail else []
        )
        action_eligibility: dict[str, Any] | None = None
        if sanitized_detail is not None:
            st = str(sanitized_detail.get("canonical_status") or "")
            elig_fn = getattr(gateway, "get_grievance_action_eligibility", None)
            if callable(elig_fn):
                try:
                    action_eligibility = elig_fn(citizen, canonical_ref, st)
                except Exception:
                    action_eligibility = _derive_action_eligibility(st)
            else:
                action_eligibility = _derive_action_eligibility(st)
            sanitized_detail["action_eligibility"] = action_eligibility
        notifications = (
            gateway.list_notifications(citizen, limit=5) if args.include_notifications else []
        )
        return {
            "lookup_mode": "by_reference",
            "tracking_ref": (
                str(sanitized_detail.get("tracking_ref") or canonical_ref)
                if sanitized_detail is not None
                else canonical_ref
            ),
            "lookup_status": (
                "found" if sanitized_detail is not None else "not_found_or_unauthorized"
            ),
            "found": sanitized_detail is not None,
            "total_matching": 1 if sanitized_detail is not None else 0,
            "resolved_count": 1
            if sanitized_detail and sanitized_detail.get("canonical_status") == "RESOLVED"
            else 0,
            "closed_count": 1
            if sanitized_detail and sanitized_detail.get("canonical_status") == "CLOSED"
            else 0,
            "reopened_count": 1
            if sanitized_detail and sanitized_detail.get("canonical_status") == "REOPENED"
            else 0,
            "resolution_proof_summary": proof_summary,
            "action_eligibility": action_eligibility,
            "grievances": [sanitized_detail] if sanitized_detail is not None else [],
            "notifications": notifications,
        }

    try:
        raw_items = gateway.list_grievances(citizen, status_filter=args.status_filter)
    except Exception:
        return {
            "lookup_mode": args.lookup_mode,
            "lookup_status": "unavailable",
            "found": False,
            "total_matching": 0,
            "counts_by_status": {},
            "counts_by_status_labeled": {},
            "resolved_count": 0,
            "closed_count": 0,
            "reopened_count": 0,
            "needs_clarification_count": 0,
            "overdue_count": 0,
            "resolution_proof_summary": {
                "evidence_lookup_status": "unavailable",
                "total_resolved_or_closed": 0,
                "verified_count": 0,
                "unverifiable_count": 0,
                "with_resolution_evidence": 0,
                "without_resolution_evidence": 0,
                "partial_coverage": False,
                "citizen_original_attachments_excluded": True,
                "per_case": [],
            },
            "grievances": [],
            "notifications": [],
        }
    sanitized = [_sanitize_list_item(i) for i in raw_items]

    # Dynamic in-memory filtering on structured parameters (after RLS owner-scoped fetch)
    d_from = _parse_iso_date(args.date_from)
    d_to = _parse_iso_date(args.date_to)
    filtered: list[dict[str, Any]] = []
    for item in sanitized:
        if args.canonical_status and item.get("canonical_status") != args.canonical_status:
            continue
        if args.category_name and (
            args.category_name.lower() not in str(item.get("category_name") or "").lower()
        ):
            continue
        if args.department_name and (
            args.department_name.lower() not in str(item.get("department_name") or "").lower()
        ):
            continue
        created_d = _parse_iso_date(item.get("created_at"))
        if d_from and (created_d is None or created_d < d_from):
            continue
        if d_to and (created_d is None or created_d > d_to):
            continue
        filtered.append(item)

    filtered.sort(key=lambda x: str(x.get("created_at") or ""), reverse=True)
    counts_by_status = dict(Counter(str(i.get("canonical_status") or "UNKNOWN") for i in filtered))
    counts_by_status_labeled = dict(
        Counter(
            localize_status_label(str(i.get("canonical_status") or "UNKNOWN"), locale)
            for i in filtered
        )
    )
    resolved_items = [i for i in filtered if i.get("canonical_status") == "RESOLVED"]
    closed_items = [i for i in filtered if i.get("canonical_status") == "CLOSED"]
    reopened_items = [i for i in filtered if i.get("canonical_status") == "REOPENED"]
    clarification_items = [
        i for i in filtered if i.get("canonical_status") == "NEEDS_CLARIFICATION"
    ]
    now_utc = datetime.now(UTC)
    overdue_count = 0
    for item in filtered:
        st = str(item.get("canonical_status") or "")
        if st in {"RESOLVED", "CLOSED", "DRAFT"}:
            continue
        due_raw = item.get("sla_due_at")
        if due_raw:
            raw_due_str = str(due_raw).strip()
            try:
                if len(raw_due_str) == 10 and "T" not in raw_due_str:
                    # Treat date-only SLA deadline as end of day IST (23:59:59+05:30).
                    d_only = date.fromisoformat(raw_due_str)
                    due_dt = datetime(
                        d_only.year, d_only.month, d_only.day, 23, 59, 59, tzinfo=_IST_TZ
                    )
                else:
                    due_dt = datetime.fromisoformat(raw_due_str.replace("Z", "+00:00"))
                    if due_dt.tzinfo is None:
                        due_dt = due_dt.replace(tzinfo=_IST_TZ)
                if due_dt.astimezone(UTC) < now_utc:
                    overdue_count += 1
            except ValueError:
                pass

    # Inspect authoritative resolution proof across ALL matching resolved/closed grievances
    # (never truncated to 5 for aggregate counts; display list per_case capped at 5).
    resolution_proof_summary = _build_proof_summary(gateway, citizen, resolved_items + closed_items)

    if args.lookup_mode == "summary_counts":
        selected = filtered[: args.limit]
    elif args.lookup_mode == "latest":
        selected = filtered[:1]
        if selected and selected[0].get("tracking_ref"):
            ref = str(selected[0]["tracking_ref"])
            try:
                detail = gateway.get_grievance_detail(citizen, ref)
            except Exception:
                detail = None
            if detail is not None:
                clean_d = _sanitize_detail_item(detail)
                st = str(clean_d.get("canonical_status") or "")
                elig_fn = getattr(gateway, "get_grievance_action_eligibility", None)
                try:
                    clean_d["action_eligibility"] = (
                        elig_fn(citizen, ref, st)
                        if callable(elig_fn)
                        else _derive_action_eligibility(st)
                    )
                except Exception:
                    clean_d["action_eligibility"] = _derive_action_eligibility(st)
                selected = [clean_d]
    else:
        selected = filtered[: args.limit]

    notifications = (
        gateway.list_notifications(citizen, limit=5) if args.include_notifications else []
    )
    return {
        "lookup_mode": args.lookup_mode,
        "total_matching": len(filtered),
        "counts_by_status": counts_by_status,
        "counts_by_status_labeled": counts_by_status_labeled,
        "resolved_count": len(resolved_items),
        "closed_count": len(closed_items),
        "reopened_count": len(reopened_items),
        "needs_clarification_count": len(clarification_items),
        "overdue_count": overdue_count,
        "resolution_proof_summary": resolution_proof_summary,
        "grievances": selected,
        "notifications": notifications,
    }


def _build_proof_summary(
    gateway: PersonalGrievanceGateway,
    citizen: AuthenticatedCitizen,
    target_items: list[dict[str, Any]],
) -> dict[str, Any]:
    """Aggregate authoritative resolution proof over EVERY matching resolved/closed case."""
    refs = [str(i.get("tracking_ref") or "").strip() for i in target_items if i.get("tracking_ref")]
    if not refs:
        return {
            "evidence_lookup_status": "not_applicable",
            "total_resolved_or_closed": 0,
            "verified_count": 0,
            "unverifiable_count": 0,
            "with_resolution_evidence": 0,
            "without_resolution_evidence": 0,
            "partial_coverage": False,
            "citizen_original_attachments_excluded": True,
            "per_case": [],
        }

    batch_fn = getattr(gateway, "get_resolution_evidence_batch", None)
    single_fn = getattr(gateway, "get_resolution_evidence_summary", None)
    results_by_ref: dict[str, dict[str, Any]] = {}
    unverifiable = 0
    saw_unavailable = False

    if callable(batch_fn):
        try:
            raw_map = batch_fn(citizen, refs)
            if isinstance(raw_map, dict):
                results_by_ref = raw_map
        except Exception:
            results_by_ref = {}
            saw_unavailable = True
    elif callable(single_fn):
        for ref in refs:
            try:
                ev = single_fn(citizen, ref)
                if isinstance(ev, dict):
                    results_by_ref[ref] = ev
                else:
                    unverifiable += 1
            except Exception:
                unverifiable += 1
    else:
        return {
            "evidence_lookup_status": "unavailable",
            "total_resolved_or_closed": len(refs),
            "verified_count": 0,
            "unverifiable_count": len(refs),
            "with_resolution_evidence": 0,
            "without_resolution_evidence": 0,
            "partial_coverage": False,
            "citizen_original_attachments_excluded": True,
            "per_case": [],
        }

    with_evidence = 0
    without_evidence = 0
    verified_count = 0
    proof_cases: list[dict[str, Any]] = []
    for ref in refs:
        ev_info = results_by_ref.get(ref)
        if not ev_info:
            unverifiable += 1
            continue
        status_val = str(ev_info.get("evidence_lookup_status") or "checked")
        if status_val == "unavailable":
            saw_unavailable = True
            unverifiable += 1
            continue
        if status_val == "failed":
            unverifiable += 1
            continue
        verified_count += 1
        cnt = int(ev_info.get("resolution_evidence_count", 0))
        if cnt > 0:
            with_evidence += 1
        else:
            without_evidence += 1
        if len(proof_cases) < 5:
            proof_cases.append(ev_info)

    if verified_count == 0 and unverifiable > 0:
        overall_status = "unavailable" if saw_unavailable else "failed"
    elif unverifiable > 0:
        overall_status = "partial"
    else:
        overall_status = "checked"

    return {
        "evidence_lookup_status": overall_status,
        "total_resolved_or_closed": len(refs),
        "verified_count": verified_count,
        "unverifiable_count": unverifiable,
        "with_resolution_evidence": with_evidence,
        "without_resolution_evidence": without_evidence,
        "partial_coverage": overall_status == "partial",
        "citizen_original_attachments_excluded": True,
        "per_case": proof_cases,
    }


def format_personal_grievance_card(
    data: dict[str, Any],
    locale: SupportedLocale = "en",
    *,
    user_query: str = "",
) -> str:
    """Deterministically format localized, multi-intent personal grievance answers."""
    total = int(data.get("total_matching", 0))
    grievances: list[dict[str, Any]] = data.get("grievances") or []
    counts_labeled: dict[str, int] = data.get("counts_by_status_labeled") or {}
    if not counts_labeled and data.get("counts_by_status"):
        counts_labeled = {
            localize_status_label(k, locale): int(v)
            for k, v in (data.get("counts_by_status") or {}).items()
        }

    if lookup_mode_val := str(data.get("lookup_mode") or ""):
        if lookup_mode_val == "by_reference":
            ref_label = str(data.get("tracking_ref") or "").strip() or "that reference"
            lookup_status = str(data.get("lookup_status") or "")
            if lookup_status == "unavailable":
                if locale == "hi":
                    return (
                        f"मैं अभी {ref_label} की स्थिति सत्यापित नहीं कर पा रहा हूँ क्योंकि "
                        "रिकॉर्ड सेवा अस्थायी रूप से अनुपलब्ध है। कृपया दोबारा प्रयास करें या "
                        "'मेरी शिकायतें' में सीधे देखें।"
                    )
                if locale == "mr":
                    return (
                        f"रेकॉर्ड सेवा तात्पुरती अनुपलब्ध असल्याने मी सध्या {ref_label} ची स्थिती "
                        "तपासू शकत नाही. कृपया पुन्हा प्रयत्न करा किंवा 'माझ्या तक्रारी' मध्ये थेट पहा."
                    )
                return (
                    f"I cannot verify the current status of {ref_label} right now because the "
                    "grievance record service is temporarily unavailable. Please retry or check "
                    "My Grievances directly."
                )
            if total == 0 or not grievances:
                if locale == "hi":
                    return (
                        f"मुझे आपके साइन-इन खाते में {ref_label} नहीं मिली "
                        "(या इसे देखने की अनुमति नहीं है)। "
                        "कृपया संदर्भ संख्या जाँचें या 'मेरी शिकायतें' में अपनी शिकायतें देखें।"
                    )
                if locale == "mr":
                    return (
                        f"तुमच्या साइन-इन खात्यात {ref_label} आढळली नाही "
                        "(किंवा ती पाहण्याची परवानगी नाही). "
                        "कृपया संदर्भ क्रमांक तपासा किंवा 'माझ्या तक्रारी' मध्ये पहा."
                    )
                return (
                    f"I could not find {ref_label} in your signed-in account, or you do not have "
                    "access to view it. Please check the tracking reference or open My Grievances."
                )

    if str(data.get("lookup_status") or "") == "unavailable" and (total == 0 or not grievances):
        if locale == "hi":
            return (
                "शिकायत रिकॉर्ड सेवा अस्थायी रूप से अनुपलब्ध होने के कारण मैं अभी आपकी "
                "शिकायतों की सूची सत्यापित नहीं कर सकता। कृपया दोबारा प्रयास करें या "
                "'मेरी शिकायतें' देखें।"
            )
        if locale == "mr":
            return (
                "तक्रार रेकॉर्ड सेवा तात्पुरती अनुपलब्ध असल्यामुळे मी सध्या तुमच्या तक्रारींची "
                "यादी तपासू शकत नाही. कृपया पुन्हा प्रयत्न करा किंवा 'माझ्या तक्रारी' पहा."
            )
        return (
            "I cannot verify your grievance list right now because the record service is "
            "temporarily unavailable. Please retry or check My Grievances directly."
        )

    if total == 0 or not grievances:
        if locale == "hi":
            return "आपके खाते में इस फ़िल्टर से संबंधित कोई शिकायत नहीं मिली।"
        if locale == "mr":
            return "तुमच्या खात्यात या फिल्टरशी जुळणारी कोणतीही तक्रार आढळली नाही."
        return "No grievances matching your request were found in your account."

    facets = detect_query_facets(user_query) if user_query else set()
    lookup_mode = str(data.get("lookup_mode") or "")
    if lookup_mode == "by_reference":
        detail_lines = _format_grievance_rows(grievances, locale)
        latest_upd = grievances[0].get("latest_citizen_update")
        if isinstance(latest_upd, dict):
            note = str(latest_upd.get("citizen_visible_note") or "").strip()
            changed = format_authoritative_date(latest_upd.get("changed_at"))
            if note:
                if locale == "hi":
                    detail_lines.append(
                        f"नवीनतम अद्यतन ({changed}): {note}" if changed else f"नवीनतम अद्यतन: {note}"
                    )
                elif locale == "mr":
                    detail_lines.append(
                        f"नवीनतम अद्यतन ({changed}): {note}" if changed else f"नवीनतम अद्यतन: {note}"
                    )
                else:
                    detail_lines.append(
                        f"Latest update ({changed}): {note}"
                        if changed
                        else f"Latest update: {note}"
                    )
        # Always distinguish resolution proof from original citizen intake attachments
        # when user asks about proof OR when the referenced grievance is resolved/closed.
        ref_status = str(grievances[0].get("canonical_status") or "").upper()
        extra_facets = set(facets)
        if ref_status in {"RESOLVED", "CLOSED"}:
            extra_facets.add("resolution_proof")
        extra_facets.discard("count")
        extra_facets.discard("pending")
        extra_facets.discard("resolved")
        if extra_facets:
            facet_lines = summarize_unanswered_facets(extra_facets, data, locale)
            if facet_lines:
                detail_lines.extend(facet_lines)
        return "\n".join(detail_lines)

    if facets and (
        "resolved" in facets
        or "resolution_proof" in facets
        or "reopened" in facets
        or "overdue" in facets
        or "clarification" in facets
        or "dispute" in facets
        or "edit_correction" in facets
    ):
        facet_lines = summarize_unanswered_facets(facets, data, locale)
        wants_rows = lookup_mode in {"latest", "list_recent", "filtered"} or (
            "latest" in facets and lookup_mode != "summary_counts"
        )
        if facet_lines:
            if wants_rows:
                detail_lines = _format_grievance_rows(grievances, locale)
                return "\n".join([*detail_lines, *facet_lines])
            return "\n".join(facet_lines)

    if lookup_mode == "summary_counts":
        breakdown = ", ".join(f"{k}: {v}" for k, v in sorted(counts_labeled.items()))
        if locale == "hi":
            return f"आपके खाते में कुल {total} शिकायतें हैं ({breakdown})।"
        if locale == "mr":
            return f"तुमच्या खात्यात एकूण {total} तक्रारी आहेत ({breakdown})."
        return f"You have {total} grievance(s) on record ({breakdown})."

    rows = _format_grievance_rows(grievances, locale)
    if total > len(rows):
        if locale == "hi":
            rows.append(
                f"(कुल {total} में से {len(rows)} शिकायतें दिख रही हैं — सभी देखने के लिए 'मेरी शिकायतें' खोलें।)"
            )
        elif locale == "mr":
            rows.append(
                f"(एकूण {total} पैकी {len(rows)} तक्रारी दिसत आहेत — "
                "सर्व पाहण्यासाठी 'माझ्या तक्रारी' उघडा.)"
            )
        else:
            rows.append(
                f"(Showing {len(rows)} of {total} grievance(s) — open My Grievances to view all.)"
            )
    return "\n".join(rows)


def _format_grievance_rows(grievances: list[dict[str, Any]], locale: SupportedLocale) -> list[str]:
    lines: list[str] = []
    for g in grievances[:5]:
        ref = g.get("tracking_ref") or "N/A"
        status_raw = str(g.get("canonical_status") or "UNKNOWN").upper()
        status = (
            CANONICAL_STATUS_LABELS[status_raw]
            if locale == "en" and status_raw in CANONICAL_STATUS_LABELS
            else localize_status_label(status_raw, locale)
        )
        dept = g.get("department_name") or "Pending assignment"
        due = format_authoritative_date(g.get("sla_due_at")) or "Not recorded"
        title = g.get("title") or ""
        if locale == "hi":
            lines.append(f"• {ref} ({title}): स्थिति {status}, विभाग {dept}, SLA देय तिथि: {due}")
        elif locale == "mr":
            lines.append(f"• {ref} ({title}): स्थिती {status}, विभाग {dept}, SLA अंतिम तारीख: {due}")
        else:
            lines.append(f"• {ref} ({title}): Status {status}, Department: {dept}, SLA due: {due}")
    return lines
