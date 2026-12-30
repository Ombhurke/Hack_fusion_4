"""Citizen-scoped, privacy-safe grievance lookup helpers for voice tools.

Design invariants:
- ALWAYS strictly scoped to `citizen_user_id` (authenticated session owner) — NEVER
  discloses another citizen's grievance regardless of spoken tracking reference.
- Redacts titles/locations for sensitive or identity-hiding cases (`grievances` OR
  `category_master` flags).
- Accepts raw UUIDs, full tracking refs (`LS-2026-0CEED55F`), hyphen-stripped ASR
  transcripts (`LS2026-0CED55F`), and unique close matches strictly within the
  citizen's own grievances.
"""

from __future__ import annotations

import difflib
import re
import uuid
from typing import Any

from app.core.config import Settings
from app.core.database import open_backend_service_transaction
from app.features.whatsapp.templates import format_sla_deadline_ist


def _norm_ref(raw: str) -> str:
    return re.sub(r"[^A-Z0-9]", "", (raw or "").upper())


def _safe_title(title: str | None, protected: bool) -> str:
    if protected:
        return "Protected grievance (details hidden for privacy)"
    return " ".join((title or "").split())[:140] or "Civic grievance"


def load_citizen_grievance_summary(
    settings: Settings,
    citizen_user_id: uuid.UUID,
    *,
    recent_limit: int = 8,
) -> dict[str, Any]:
    """Return total count, status counts, and latest citizen-owned grievances."""
    with open_backend_service_transaction(settings) as conn:
        rows = conn.execute(
            """
            SELECT g.id::text, g.tracking_ref, g.title, g.status::text, g.priority::text,
                   d.department_name, c.category_name, g.sla_due_at, g.updated_at,
                   COALESCE(g.is_sensitive, false) OR COALESCE(c.sensitive, false)
                       OR COALESCE(g.identity_hiding, false) OR COALESCE(c.identity_hiding, false) AS protected
            FROM app.grievances g
            LEFT JOIN app.departments d ON d.id = g.department_id
            LEFT JOIN app.category_master c ON c.category_id = g.category_id
            WHERE g.citizen_user_id = %s::uuid
            ORDER BY g.updated_at DESC
            """,
            (str(citizen_user_id),),
        ).fetchall()

    by_status: dict[str, int] = {}
    recent: list[dict[str, Any]] = []
    for idx, r in enumerate(rows):
        st = str(r[3] or "UNKNOWN")
        by_status[st] = by_status.get(st, 0) + 1
        if idx < recent_limit:
            protected = bool(r[9])
            recent.append(
                {
                    "tracking_ref": str(r[1]),
                    "title": _safe_title(r[2], protected),
                    "status": st,
                    "priority": str(r[4] or "MEDIUM"),
                    "department": str(r[5] or "Assigned Department"),
                    "category": str(r[6] or "General"),
                    "sla_deadline_ist": format_sla_deadline_ist(r[7]),
                    "updated_at_ist": format_sla_deadline_ist(r[8]),
                }
            )
    return {
        "total_count": len(rows),
        "by_status": by_status,
        "recent_grievances": recent,
    }


def resolve_citizen_grievance_status(
    settings: Settings,
    citizen_user_id: uuid.UUID,
    identifier: str,
) -> dict[str, Any] | None:
    """Resolve a citizen-owned grievance by UUID, tracking_ref, or unique ASR close match."""
    raw = (identifier or "").strip()
    if not raw:
        return None

    parsed_uuid: uuid.UUID | None = None
    try:
        parsed_uuid = uuid.UUID(raw)
    except ValueError:
        parsed_uuid = None

    with open_backend_service_transaction(settings) as conn:
        rows = conn.execute(
            """
            SELECT g.id::text, g.tracking_ref, g.title, g.status::text, g.priority::text,
                   d.department_name, c.category_name, g.broad_locality, g.broad_taluka,
                   g.sla_due_at, g.created_at, g.updated_at, g.version,
                   COALESCE(g.is_sensitive, false) OR COALESCE(c.sensitive, false)
                       OR COALESCE(g.identity_hiding, false) OR COALESCE(c.identity_hiding, false) AS protected
            FROM app.grievances g
            LEFT JOIN app.departments d ON d.id = g.department_id
            LEFT JOIN app.category_master c ON c.category_id = g.category_id
            WHERE g.citizen_user_id = %s::uuid
            ORDER BY g.updated_at DESC
            """,
            (str(citizen_user_id),),
        ).fetchall()

    if not rows:
        return None

    matched = None
    match_kind = "exact"
    if parsed_uuid is not None:
        target = str(parsed_uuid)
        matched = next((r for r in rows if str(r[0]) == target), None)
    else:
        norm_in = _norm_ref(raw)
        if not norm_in:
            return None
        by_norm = {_norm_ref(str(r[1])): r for r in rows if r[1]}
        if norm_in in by_norm:
            matched = by_norm[norm_in]
        else:
            # Handle minor ASR typos (e.g. "LS2026-0CED55F" -> "LS-2026-0CEED55F") strictly within own cases.
            close = difflib.get_close_matches(norm_in, list(by_norm.keys()), n=2, cutoff=0.78)
            if len(close) == 1 or (
                len(close) == 2
                and difflib.SequenceMatcher(None, norm_in, close[0]).ratio()
                - difflib.SequenceMatcher(None, norm_in, close[1]).ratio()
                >= 0.08
            ):
                matched = by_norm[close[0]]
                match_kind = "approximate_own_case"

    if matched is None:
        return None

    protected = bool(matched[13])
    loc_parts = [p.strip() for p in (matched[7], matched[8]) if p and str(p).strip()]
    area = "Restricted (sensitive case)" if protected else (", ".join(dict.fromkeys(loc_parts)) or "Not specified")
    return {
        "grievance_id": str(matched[0]),
        "reference_code": str(matched[1]),
        "tracking_ref": str(matched[1]),
        "title": _safe_title(matched[2], protected),
        "status_label": str(matched[3]),
        "status": str(matched[3]),
        "priority": str(matched[4] or "MEDIUM"),
        "department": str(matched[5] or "Assigned Department"),
        "category": str(matched[6] or "General"),
        "area": area,
        "case_version": int(matched[12] or 1),
        "submitted_at_ist": format_sla_deadline_ist(matched[10]),
        "updated_at": matched[11].isoformat() if matched[11] else None,
        "updated_at_ist": format_sla_deadline_ist(matched[11]),
        "sla_deadline_ist": format_sla_deadline_ist(matched[9]),
        "match_kind": match_kind,
    }
