"""LangGraph-backed Multi-Step Citizen Support & Guidance Agent Harness.

Inspired by event-sourced server-harness agent architectures (e.g. MausBot/OpenMausBot):
- Thread-scoped LangGraph StateGraphs with MemorySaver checkpointing per session_id.
- Graph 1 (SupportTurnGraph): Safety gate -> Context prep -> Model -> Allow-listed Tools ->
  Semantic Navigation/Guidance resolution -> Atomic session persistence.
- Graph 2 (GuidanceLoopGraph): Live DOM observation ingestion -> Progress verification ->
  Async-load-aware multi-step planning -> Atomic guidance checkpointing.
"""

from __future__ import annotations

import asyncio
import logging
import math
import re
import time
import uuid
from dataclasses import dataclass
from datetime import date, datetime, timedelta
from typing import Any, Literal, TypedDict
from zoneinfo import ZoneInfo

from langgraph.checkpoint.memory import MemorySaver
from langgraph.graph import END, START, StateGraph

from app.core.auth import AuthenticatedCitizen
from app.features.ai_support.app_navigator_agent import NavigationSubAgent
from app.features.ai_support.attachment_intelligence import AttachmentBatchAnalysis
from app.features.ai_support.catalog_drafting import (
    synthesize_unified_grievance_draft,
)
from app.features.ai_support.catalog_grounding import (
    CatalogSnapshot,
    format_catalog_prompt_context,
    ground_grievance_draft,
    load_catalog_snapshot,
    sanitize_incident_date_value,
    sanitize_incident_duration_value,
    sanitize_reference_number_value,
)
from app.features.ai_support.config import AiSupportSettings
from app.features.ai_support.draft_coherence import (
    DraftCoherenceVerdict,
    default_coherence_fallback_question,
    verify_draft_coherence,
)
from app.features.ai_support.errors import (
    SupportErrorCode,
    SupportRuntimeError,
    build_safe_error_envelope,
)
from app.features.ai_support.guardrails import (
    build_system_prompt,
    detect_prompt_injection_or_secret_probe,
    emergency_response_text,
    injection_refusal_text,
    is_emergency_utterance,
    quarantine_injection_and_extract_safe_civic_remainder,
    sanitize_assistant_reply,
    sanitize_suggested_actions,
    scrub_personal_data_for_cloud,
)
from app.features.ai_support.guidance_graph import (
    GuidanceLoopGraphState,
    GuidanceLoopLangGraphRunner,
    _detect_loading_state,
    _format_live_elements_prompt,
)
from app.features.ai_support.intent import is_tool_allowed_for_intent, resolve_intent
from app.features.ai_support.memory import (
    BoundedMemoryManager,
    build_draft_summaries,
    derive_draft_label,
    new_draft_id,
    suspend_draft_copy,
)
from app.features.ai_support.provider import (
    DraftFieldPatch,
    PromptImageInput,
    SupportLLMProvider,
    SupportLLMRequest,
    SupportLLMResponse,
)
from app.features.ai_support.response_validation import (
    DraftLifecycleStage,
    EvidencePolicy,
    assess_evidence_policy,
    build_draft_evidence_prompt,
    evaluate_turn_coverage_and_consistency,
    validate_and_reconcile_turn_response,
)
from app.features.ai_support.schemas import (
    CitationItem,
    ClientSupportContext,
    DynamicGuideAction,
    GrievanceDraftProgressState,
    GrievanceDraftSummary,
    GuidanceSessionState,
    LocationSource,
    PrefilledGrievanceDraft,
    RequestIntentItem,
    SendSupportMessageRequest,
    SessionAttachmentSummary,
    SuggestedAction,
    SupportedLocale,
    SupportMessageRecord,
    SupportMessageResponse,
    SupportSessionRecord,
    ToolExecutionSummary,
)
from app.features.ai_support.session_manager import SupportSessionManager
from app.features.ai_support.skills import compose_skill_prompt_block
from app.features.ai_support.telemetry import InMemoryTelemetryEmitter
from app.features.ai_support.tool_registry import SupportToolRegistry
from app.features.ai_support.tool_validation import (
    ToolExecutionContext,
    extract_tracking_refs,
    normalize_tracking_ref,
)

logger = logging.getLogger(__name__)


_ISO_DATE_RE = re.compile(r"\b(20\d{2}-\d{2}-\d{2}|19\d{2}-\d{2}-\d{2})\b")
_DAYS_DURATION_RE = re.compile(
    r"\b(?:for|from|since|past|last)?\s*(\d{1,3})\s+days?\b", re.IGNORECASE
)
_WEEKS_DURATION_RE = re.compile(
    r"\b(?:for|from|since|past|last)?\s*(\d{1,2})\s+weeks?\b", re.IGNORECASE
)
_MONTHS_DURATION_RE = re.compile(
    r"\b(?:for|from|since|past|last)?\s*(\d{1,2})\s+months?\b", re.IGNORECASE
)
_REF_CODE_RE = re.compile(
    r"(?:application|receipt|reference|ref|ticket|complaint|tracking)\s*(?:no\.?|number|id|#|:)?\s*([A-Za-z0-9][A-Za-z0-9/_-]{2,31})",
    re.IGNORECASE,
)
_IST_ZONE = ZoneInfo("Asia/Kolkata")
_VERIFIED_LOCATION_SOURCES = frozenset(
    {"current_turn_text", "live_gps_confirmed", "user_confirmed_suggestion"}
)
_LOC_TOKEN_STOPWORDS = frozenset(
    {
        "taluka",
        "tahsil",
        "tehsil",
        "district",
        "near",
        "beside",
        "opposite",
        "behind",
        "front",
        "at",
        "in",
        "on",
        "the",
        "area",
        "city",
        "town",
        "village",
        "ward",
        "road",
        "street",
        "lane",
        "marg",
        "of",
        "for",
        "and",
        "to",
        "from",
        "a",
        "an",
        "is",
        "no",
        "not",
        "issue",
        "problem",
        "grievance",
        "complaint",
        "department",
        "service",
        "collection",
        "repair",
    }
)
_EXPLICIT_GPS_REFUSAL_RE = re.compile(
    r"\b(?:do\s+not|don'?t|no|skip|avoid|refuse|without|never)\b[^.?!\n]{0,30}\bgps\b",
    re.IGNORECASE,
)
_EXPLICIT_LOCATION_REUSE_RE = re.compile(
    r"\b(?:same\s+(?:location|place|area|address|taluka|ward|spot|landmark|street)|"
    r"reuse\s+(?:the\s+)?(?:same\s+)?location|use\s+(?:the\s+)?same\s+location)\b|"
    r"(?:उसी\s*(?:जगह|स्थान|पते)|त्याच\s*(?:ठिकाणी|पत्त्यावर|जागेवर))",
    re.IGNORECASE,
)
_MISSING_FIELD_CANONICAL_MAP: dict[str, str] = {
    "category": "category",
    "category_id": "category",
    "category_name": "category",
    "subcategory": "category",
    "department": "category",
    "department_name": "category",
    "taluka": "taluka",
    "taluka_name": "taluka",
    "jurisdiction": "taluka",
    "jurisdiction_id": "taluka",
    "locality": "locality",
    "address": "locality",
    "landmark": "locality",
    "ward": "locality",
    "area": "locality",
    "location": "location_confirmation",
    "location_confirmation": "location_confirmation",
    "confirmed_location": "location_confirmation",
    "incident_timing": "incident_timing",
    "incident_date": "incident_timing",
    "incident_duration": "incident_timing",
    "timing": "incident_timing",
    "duration": "incident_timing",
    "when_started": "incident_timing",
    "start_date": "incident_timing",
    "desired_outcome": "desired_outcome",
    "resolution": "desired_outcome",
    "requested_action": "desired_outcome",
    "expected_resolution": "desired_outcome",
    "outcome": "desired_outcome",
}


def _normalize_loc_text(text: str) -> str:
    return re.sub(r"[^a-z0-9\u0900-\u097f]+", " ", (text or "").lower()).strip()


def _meaningful_tokens(text: str) -> set[str]:
    norm = _normalize_loc_text(text)
    if not norm:
        return set()
    return {
        tok
        for tok in norm.split()
        if tok not in _LOC_TOKEN_STOPWORDS and (len(tok) >= 3 or tok.isdigit())
    }


def _text_evidence_matches(candidate: str, evidence_text: str) -> bool:
    """Return True only if candidate phrase/tokens are genuinely backed by evidence_text."""
    norm_cand = _normalize_loc_text(candidate)
    norm_ev = _normalize_loc_text(evidence_text)
    if not norm_cand or not norm_ev:
        return False
    if norm_cand in norm_ev:
        return True
    cand_tokens = _meaningful_tokens(norm_cand)
    ev_tokens = _meaningful_tokens(norm_ev)
    if not cand_tokens or not ev_tokens:
        return False
    overlap = cand_tokens & ev_tokens
    if not overlap:
        return False
    if len(cand_tokens) == 1:
        tok = next(iter(cand_tokens))
        return tok in ev_tokens and len(tok) >= 3
    return (len(overlap) / len(cand_tokens)) >= 0.65


def _explicit_gps_refusal_in_text(text: str) -> bool:
    return bool(_EXPLICIT_GPS_REFUSAL_RE.search(text or ""))


def _explicit_location_reuse_in_text(text: str) -> bool:
    return bool(_EXPLICIT_LOCATION_REUSE_RE.search(text or ""))


_LOC_FACT_KEYS = frozenset({"locality", "taluka", "taluka_name", "jurisdiction_id"})
_FALSE_PREFILL_CLAIM_RE = re.compile(
    r"(?:pre[- ]?fill(?:ed|ing)?\s+(?:your|the)\s+(?:grievance\s+)?form"
    r"|draft\s+is\s+(?:now\s+)?complete"
    r"|form\s+is\s+(?:now\s+)?ready\s+and\s+has\s+been\s+pre[- ]?filled"
    r"|click\s+submit\s+to\s+send\s+it)",
    re.IGNORECASE,
)


def _loc_claim_key(taluka: str, locality: str) -> tuple[str, str]:
    return (_normalize_loc_text(taluka), _normalize_loc_text(locality))


def recompute_draft_missing_fields(
    draft: GrievanceDraftProgressState,
    *,
    llm_missing_fields: list[str] | None = None,
    blocked_for_coherence: bool = False,
    coherence_fields: list[str] | None = None,
) -> list[str]:
    """Deterministically compute missing_fields strictly from actual stored draft fields."""
    has_category = bool(draft.category_id.strip() or draft.category_name.strip())
    has_taluka = bool(draft.taluka_name.strip() or draft.jurisdiction_id.strip())
    has_locality = bool(draft.locality.strip())
    has_confirmed_loc = bool(draft.location_confirmed and (has_taluka or has_locality))
    has_timing = bool(draft.incident_duration or draft.incident_date)
    has_outcome = bool(draft.desired_outcome.strip())

    satisfied_slots: set[str] = set()
    if has_category:
        satisfied_slots.add("category")
    if has_taluka:
        satisfied_slots.add("taluka")
    if has_locality:
        satisfied_slots.add("locality")
    if has_confirmed_loc:
        satisfied_slots.add("location_confirmation")
    if has_timing:
        satisfied_slots.add("incident_timing")
    if has_outcome:
        satisfied_slots.add("desired_outcome")

    missing: list[str] = []

    def _add(name: str) -> None:
        clean = str(name or "").strip()[:64]
        if clean and clean not in missing:
            missing.append(clean)

    if not has_category:
        _add("category")
    if not has_taluka:
        _add("taluka")
    if not has_locality:
        _add("locality")
    if not has_confirmed_loc:
        _add("location_confirmation")
    if not has_timing:
        _add("incident_timing")
    if not has_outcome:
        _add("desired_outcome")

    if blocked_for_coherence and coherence_fields:
        for field_name in coherence_fields:
            _add(field_name)

    if llm_missing_fields:
        for raw_field in llm_missing_fields:
            clean = str(raw_field or "").strip()
            if not clean:
                continue
            canon = _MISSING_FIELD_CANONICAL_MAP.get(clean.lower())
            if canon and canon in satisfied_slots:
                continue
            if canon:
                _add(canon)
            else:
                _add(clean)

    return missing[:12]


def verify_per_draft_location_evidence(
    *,
    target_draft: GrievanceDraftProgressState,
    candidate_taluka: str,
    candidate_locality: str,
    candidate_jurisdiction_id: str,
    location_evidence_text: str | None,
    current_turn_text: str,
    client_context: ClientSupportContext | None,
    claimed_locations_by_other_drafts: set[tuple[str, str]] | None = None,
    allow_cross_draft_reuse_from: GrievanceDraftProgressState | None = None,
    clear_implausible: bool = False,
) -> tuple[bool, LocationSource, str, str, str]:
    """Verify incident location strictly for one draft without cross-draft leakage.

    Never trusts model self-asserted ``location_confirmed`` flags and never scans
    whole-conversation history from unrelated drafts.

    Returns ``(confirmed, source, verified_taluka, verified_locality, verified_jurisdiction_id)``.
    """
    if clear_implausible:
        return (False, "unset", "", "", "")

    cand_tal = (candidate_taluka or "").strip()
    cand_loc = (candidate_locality or "").strip()
    cand_jur = (candidate_jurisdiction_id or "").strip()
    ev_quote = (location_evidence_text or "").strip()
    turn_text = (current_turn_text or "").strip()
    other_claims = claimed_locations_by_other_drafts or set()

    # Use explicit location_evidence_text ONLY if it itself is grounded in current_turn_text.
    scoped_ev_text = turn_text
    if ev_quote:
        if _text_evidence_matches(ev_quote, turn_text):
            scoped_ev_text = ev_quote
        else:
            # Ungrounded quote fabricated by the model cannot verify a location.
            scoped_ev_text = turn_text

    # 1. Explicit user-authorized cross-draft reuse.
    if (
        allow_cross_draft_reuse_from is not None
        and allow_cross_draft_reuse_from.location_confirmed
        and allow_cross_draft_reuse_from.location_source in _VERIFIED_LOCATION_SOURCES
        and (
            allow_cross_draft_reuse_from.locality.strip()
            or allow_cross_draft_reuse_from.taluka_name.strip()
        )
        and _explicit_location_reuse_in_text(turn_text)
    ):
        return (
            True,
            "user_confirmed_suggestion",
            allow_cross_draft_reuse_from.taluka_name.strip(),
            allow_cross_draft_reuse_from.locality.strip(),
            allow_cross_draft_reuse_from.jurisdiction_id.strip(),
        )

    gps_refused = _explicit_gps_refusal_in_text(turn_text)
    gps_coords_valid = bool(
        client_context is not None
        and client_context.gps_latitude is not None
        and client_context.gps_longitude is not None
        and math.isfinite(client_context.gps_latitude)
        and math.isfinite(client_context.gps_longitude)
        and -90.0 <= client_context.gps_latitude <= 90.0
        and -180.0 <= client_context.gps_longitude <= 180.0
    )
    # Require valid in-state service coordinates when coordinates are provided so
    # bogus/out-of-state GPS fixes cannot auto-confirm an incident location.
    gps_coords_in_service_area = bool(
        gps_coords_valid
        and client_context is not None
        and 15.5 <= client_context.gps_latitude <= 22.2
        and 72.5 <= client_context.gps_longitude <= 81.1
    )
    gps_accuracy_ok = bool(
        client_context is not None
        and (
            client_context.gps_accuracy_metres is None
            or (
                math.isfinite(client_context.gps_accuracy_metres)
                and 0.0 <= client_context.gps_accuracy_metres <= 5000.0
            )
        )
    )
    has_live_gps = bool(
        not gps_refused
        and client_context is not None
        and client_context.gps_available is True
        and gps_accuracy_ok
        and (
            (
                bool((client_context.gps_address or "").strip())
                and (not gps_coords_valid or gps_coords_in_service_area)
            )
            or gps_coords_in_service_area
        )
    )
    suggested_loc_clean = (
        (client_context.saved_locality or "").strip() if client_context else ""
    )
    suggested_tal_clean = (
        (client_context.saved_taluka_name or "").strip() if client_context else ""
    )
    has_user_confirmed_suggestion = bool(
        client_context is not None
        and client_context.location_suggestion_confirmed is True
        and (suggested_loc_clean or suggested_tal_clean)
    )

    prev_verified = bool(
        target_draft.location_confirmed
        and target_draft.location_source in _VERIFIED_LOCATION_SOURCES
        and (target_draft.locality.strip() or target_draft.taluka_name.strip())
    )

    # Check if candidate simply echoes an unconfirmed saved profile suggestion.
    def _echoes_unconfirmed_suggestion(tal_val: str, loc_val: str) -> bool:
        if has_live_gps or has_user_confirmed_suggestion:
            return False
        tal_echo = bool(
            suggested_tal_clean
            and tal_val
            and _normalize_loc_text(tal_val) == _normalize_loc_text(suggested_tal_clean)
            and not _text_evidence_matches(suggested_tal_clean, turn_text)
        )
        loc_echo = bool(
            suggested_loc_clean
            and loc_val
            and _normalize_loc_text(loc_val) == _normalize_loc_text(suggested_loc_clean)
            and not _text_evidence_matches(suggested_loc_clean, turn_text)
        )
        if loc_echo:
            return True
        if tal_echo and not loc_val:
            return True
        return False

    if not cand_tal and not cand_loc:
        if prev_verified:
            return (
                True,
                target_draft.location_source,
                target_draft.taluka_name.strip(),
                target_draft.locality.strip(),
                target_draft.jurisdiction_id.strip(),
            )
        if has_live_gps and client_context is not None:
            gps_addr = (client_context.gps_address or "").strip()
            return (
                True,
                "live_gps_confirmed",
                suggested_tal_clean,
                gps_addr,
                (client_context.saved_jurisdiction_id or "").strip(),
            )
        if has_user_confirmed_suggestion and client_context is not None:
            return (
                True,
                "user_confirmed_suggestion",
                suggested_tal_clean,
                suggested_loc_clean,
                (client_context.saved_jurisdiction_id or "").strip(),
            )
        return (False, "unset", "", "", "")

    # Block silent theft of a location already claimed by a different draft in the same turn.
    cand_pair = _loc_claim_key(cand_tal, cand_loc)
    same_turn_collision = bool(
        (cand_tal or cand_loc)
        and cand_pair in other_claims
        and not _explicit_location_reuse_in_text(turn_text)
    )
    if same_turn_collision and not prev_verified:
        return (False, "unset", "", "", "")

    if _echoes_unconfirmed_suggestion(cand_tal, cand_loc):
        if prev_verified:
            return (
                True,
                target_draft.location_source,
                target_draft.taluka_name.strip(),
                target_draft.locality.strip(),
                target_draft.jurisdiction_id.strip(),
            )
        return (False, "unset", "", "", "")

    tal_matches_prev = bool(
        prev_verified
        and cand_tal
        and _normalize_loc_text(cand_tal) == _normalize_loc_text(target_draft.taluka_name)
    )
    loc_matches_prev = bool(
        prev_verified
        and cand_loc
        and _normalize_loc_text(cand_loc) == _normalize_loc_text(target_draft.locality)
    )

    tal_grounded_in_turn = bool(
        cand_tal
        and (
            _text_evidence_matches(cand_tal, scoped_ev_text)
            or (
                _normalize_loc_text(cand_tal) not in {k[0] for k in other_claims if k[0]}
                and _text_evidence_matches(cand_tal, turn_text)
            )
        )
    )
    loc_grounded_in_turn = bool(
        cand_loc
        and (
            _text_evidence_matches(cand_loc, scoped_ev_text)
            or (
                _normalize_loc_text(cand_loc) not in {k[1] for k in other_claims if k[1]}
                and _text_evidence_matches(cand_loc, turn_text)
            )
        )
    )

    # Check whether another draft in the same turn already claimed this exact locality/taluka
    # AND this patch did not supply its own distinct grounded quote.
    if cand_tal and _normalize_loc_text(cand_tal) in {k[0] for k in other_claims if k[0]}:
        distinct_tal_quote = bool(
            ev_quote
            and _text_evidence_matches(cand_tal, ev_quote)
            and _text_evidence_matches(ev_quote, turn_text)
        )
        if not distinct_tal_quote and not tal_matches_prev:
            tal_grounded_in_turn = False
    if cand_loc and _normalize_loc_text(cand_loc) in {k[1] for k in other_claims if k[1]}:
        distinct_loc_quote = bool(
            ev_quote
            and _text_evidence_matches(cand_loc, ev_quote)
            and _text_evidence_matches(ev_quote, turn_text)
        )
        if not distinct_loc_quote and not loc_matches_prev:
            loc_grounded_in_turn = False

    saved_jur_clean = (
        (client_context.saved_jurisdiction_id or "").strip() if client_context else ""
    )
    if has_user_confirmed_suggestion and not tal_grounded_in_turn and not loc_grounded_in_turn:
        return (
            True,
            "user_confirmed_suggestion",
            cand_tal or suggested_tal_clean,
            cand_loc or suggested_loc_clean,
            cand_jur or saved_jur_clean,
        )

    if has_live_gps and not tal_grounded_in_turn and not loc_grounded_in_turn:
        gps_addr = (client_context.gps_address or "").strip() if client_context else ""
        return (
            True,
            "live_gps_confirmed",
            cand_tal or suggested_tal_clean,
            cand_loc or gps_addr,
            cand_jur or saved_jur_clean,
        )

    verified_tal = (
        cand_tal
        if (tal_grounded_in_turn or tal_matches_prev)
        else (target_draft.taluka_name.strip() if prev_verified else "")
    )
    verified_loc = (
        cand_loc
        if (loc_grounded_in_turn or loc_matches_prev)
        else (target_draft.locality.strip() if prev_verified else "")
    )
    tal_changed = bool(
        verified_tal
        and target_draft.taluka_name.strip()
        and _normalize_loc_text(verified_tal) != _normalize_loc_text(target_draft.taluka_name)
    )
    verified_jur = (
        cand_jur
        if (cand_jur and (tal_grounded_in_turn or tal_matches_prev))
        else (
            ""
            if tal_changed
            else (target_draft.jurisdiction_id.strip() if prev_verified else "")
        )
    )

    if tal_grounded_in_turn or loc_grounded_in_turn:
        return (True, "current_turn_text", verified_tal, verified_loc, verified_jur)
    if prev_verified and (verified_tal or verified_loc):
        return (True, target_draft.location_source, verified_tal, verified_loc, verified_jur)
    return (False, "unset", "", "", "")


def _ground_patch_category(
    *,
    category_id: str | None,
    category_name: str | None,
    subcategory: str | None,
    department_name: str | None,
    catalog_snapshot: CatalogSnapshot,
) -> tuple[str, str, str, str]:
    """Ground patch category/department strictly against the live catalog snapshot."""
    cid = (category_id or "").strip()
    cname = (category_name or "").strip()
    sub = (subcategory or "").strip()
    dept = (department_name or "").strip()
    if not (cid or cname or sub or dept):
        return ("", "", "", "")
    if not catalog_snapshot.categories:
        return (cid, cname, sub, dept)
    if cid:
        by_id = next(
            (c for c in catalog_snapshot.categories if c.category_id.lower() == cid.lower()),
            None,
        )
        if by_id is not None:
            return (
                by_id.category_id,
                by_id.category_name,
                by_id.subcategory,
                by_id.department_name,
            )
    if cname:
        cname_l = cname.lower()
        sub_l = sub.lower()
        exact = next(
            (
                c
                for c in catalog_snapshot.categories
                if c.category_name.lower() == cname_l
                and (not sub_l or c.subcategory.lower() == sub_l)
            ),
            None,
        )
        if exact is not None:
            return (
                exact.category_id,
                exact.category_name,
                exact.subcategory,
                exact.department_name,
            )
    return ("", cname, sub, dept)


def _apply_draft_patch_to_state(
    *,
    target_draft: GrievanceDraftProgressState,
    patch: DraftFieldPatch,
    catalog_snapshot: CatalogSnapshot,
    current_turn_text: str,
    client_context: ClientSupportContext | None,
    claimed_locations_by_other_drafts: set[tuple[str, str]] | None = None,
    reuse_source_draft: GrievanceDraftProgressState | None = None,
    is_new_draft: bool = False,
) -> tuple[GrievanceDraftProgressState, tuple[str, str] | None]:
    """Apply one validated DraftFieldPatch onto a single target draft atomically."""
    g_cid, g_cname, g_sub, g_dept = _ground_patch_category(
        category_id=patch.category_id,
        category_name=patch.category_name,
        subcategory=patch.subcategory,
        department_name=patch.department_name,
        catalog_snapshot=catalog_snapshot,
    )
    cand_patch_tal = (patch.taluka_name or "").strip() or str(
        patch.known_facts.get("taluka_name") or patch.known_facts.get("taluka") or ""
    ).strip()
    cand_patch_loc = (patch.locality or "").strip() or str(
        patch.known_facts.get("locality") or ""
    ).strip()
    cand_patch_jur = (patch.jurisdiction_id or "").strip() or str(
        patch.known_facts.get("jurisdiction_id") or ""
    ).strip()
    loc_confirmed, loc_source, v_tal, v_loc, v_jur = verify_per_draft_location_evidence(
        target_draft=target_draft,
        candidate_taluka=cand_patch_tal,
        candidate_locality=cand_patch_loc,
        candidate_jurisdiction_id=cand_patch_jur,
        location_evidence_text=patch.location_evidence_text,
        current_turn_text=current_turn_text,
        client_context=client_context,
        claimed_locations_by_other_drafts=claimed_locations_by_other_drafts,
        allow_cross_draft_reuse_from=reuse_source_draft,
    )
    next_facts = dict(target_draft.known_facts)
    had_loc_fact = False
    had_tal_fact = False
    had_jur_fact = False
    for fk, fv in patch.known_facts.items():
        clean_k = str(fk).strip()[:64]
        clean_v = str(fv).strip()[:300]
        if clean_k and clean_v:
            # Never store unverified location strings in known_facts where they mislead later turns.
            k_low = clean_k.lower()
            if k_low in _LOC_FACT_KEYS:
                if k_low == "locality":
                    had_loc_fact = True
                elif k_low in {"taluka", "taluka_name"}:
                    had_tal_fact = True
                elif k_low == "jurisdiction_id":
                    had_jur_fact = True
                continue
            next_facts[clean_k] = clean_v
    if had_loc_fact:
        if v_loc:
            next_facts["locality"] = v_loc[:300]
        else:
            next_facts.pop("locality", None)
    if had_tal_fact:
        if v_tal:
            next_facts["taluka_name"] = v_tal[:300]
        else:
            next_facts.pop("taluka_name", None)
    if had_jur_fact:
        if v_jur:
            next_facts["jurisdiction_id"] = v_jur[:300]
        else:
            next_facts.pop("jurisdiction_id", None)
    if len(next_facts) > 20:
        next_facts = dict(list(next_facts.items())[-20:])

    next_label = (
        (patch.label or "").strip()[:120]
        if (is_new_draft or not target_draft.label.strip())
        else target_draft.label
    )
    next_date = sanitize_incident_date_value(patch.incident_date) or target_draft.incident_date
    next_dur = (
        sanitize_incident_duration_value(patch.incident_duration)
        or target_draft.incident_duration
    )
    next_ref = (
        sanitize_reference_number_value(patch.reference_number or "")
        or target_draft.reference_number
    )
    next_outcome = (patch.desired_outcome or "").strip()[:500] or target_draft.desired_outcome

    use_gps_coords = bool(loc_source == "live_gps_confirmed" and client_context is not None)
    updated = target_draft.model_copy(
        update={
            "version": target_draft.version if is_new_draft else target_draft.version + 1,
            "label": next_label or derive_draft_label(target_draft),
            "category_id": g_cid or target_draft.category_id,
            "category_name": g_cname or target_draft.category_name,
            "subcategory": g_sub or target_draft.subcategory,
            "department_name": g_dept or target_draft.department_name,
            "jurisdiction_id": v_jur,
            "taluka_name": v_tal,
            "locality": v_loc,
            "latitude": client_context.gps_latitude if use_gps_coords else target_draft.latitude,
            "longitude": client_context.gps_longitude if use_gps_coords else target_draft.longitude,
            "accuracy_metres": (
                client_context.gps_accuracy_metres
                if use_gps_coords
                else target_draft.accuracy_metres
            ),
            "location_captured_at": (
                client_context.gps_captured_at
                if use_gps_coords
                else target_draft.location_captured_at
            ),
            "location_source": loc_source,
            "location_confirmed": loc_confirmed,
            "incident_date": next_date,
            "incident_duration": next_dur,
            "reference_number": next_ref,
            "desired_outcome": next_outcome,
            "known_facts": next_facts,
        }
    )
    updated = updated.model_copy(
        update={
            "missing_fields": recompute_draft_missing_fields(updated),
        }
    )
    claim_key = _loc_claim_key(v_tal, v_loc) if (loc_confirmed and (v_tal or v_loc)) else None
    return (updated, claim_key)


def _flat_payload_targets_source_draft(
    source_draft: GrievanceDraftProgressState | None,
    flat_draft: PrefilledGrievanceDraft | None,
    new_draft_label: str | None,
) -> bool:
    """Detect legacy flat grievance_draft emitted for the source draft on a new_draft turn."""
    if source_draft is None or flat_draft is None:
        return False
    src_tokens = _meaningful_tokens(
        " ".join(
            [
                source_draft.label,
                source_draft.category_name,
                source_draft.subcategory,
                source_draft.department_name,
                source_draft.locality,
                source_draft.taluka_name,
            ]
        )
    )
    new_tokens = _meaningful_tokens(new_draft_label or "")
    flat_tokens = _meaningful_tokens(
        " ".join(
            [
                flat_draft.title,
                flat_draft.category_name,
                flat_draft.subcategory,
                flat_draft.department_name,
                flat_draft.locality,
                flat_draft.taluka_name,
            ]
        )
    )
    if not flat_tokens:
        return False
    src_overlap = len(flat_tokens & src_tokens)
    new_overlap = len(flat_tokens & new_tokens)
    if src_overlap > 0 and src_overlap >= new_overlap:
        return True
    if new_tokens and new_overlap == 0 and (flat_draft.category_name or flat_draft.department_name):
        return True
    return False


_EXPLICIT_CORRECTION_RE = re.compile(
    r"\b(?:instead\s+of|actually|change\s+(?:the\s+)?(?:category|department|issue|location|"
    r"taluka|locality)|wrong\s+(?:category|department|location)|correct\s+(?:the|this|my)|"
    r"update\s+(?:the\s+)?(?:category|department|location)|move\s+(?:it|this)\s+to|"
    r"replace\s+(?:the\s+)?(?:category|department|location)|revise\s+(?:this|the))\b|"
    r"(?:गलत\s*(?:विभाग|श्रेणी)|बदलकर|असल\s*में|चुकीच[ाेी]|बदलून)",
    re.IGNORECASE,
)


def _stem_token(tok: str) -> str:
    if len(tok) > 4 and tok.endswith("s") and not tok.endswith("ss"):
        return tok[:-1]
    return tok


def _stemmed_tokens(text: str) -> set[str]:
    return {_stem_token(t) for t in _meaningful_tokens(text)}


def _explicit_correction_intent_in_text(text: str) -> bool:
    return bool(_EXPLICIT_CORRECTION_RE.search(text or ""))


_UMBRELLA_ISSUE_TOKENS = frozenset(
    {
        "water",
        "road",
        "power",
        "electric",
        "electricity",
        "street",
        "issue",
        "issues",
        "problem",
        "problems",
        "complaint",
        "grievance",
        "service",
        "services",
        "department",
        "area",
        "near",
        "from",
        "with",
        "this",
        "that",
        "have",
        "having",
        "there",
        "here",
        "very",
        "much",
        "more",
        "also",
        "please",
        "help",
        "want",
        "report",
        "coming",
        "going",
        "getting",
        "making",
        "been",
        "since",
        "today",
        "yesterday",
        "started",
        "days",
        "week",
        "weeks",
        "month",
        "months",
        "nanded",
        "maharashtra",
        "india",
        "district",
        "taluka",
        "ward",
        "nagar",
        "chowk",
        "colony",
        "village",
        "city",
    }
)

_CONTROL_OR_CONFIRM_TURN_RE = re.compile(
    r"^\s*(?:yes|yeah|yup|no|nope|ok|okay|sure|confirm|confirmed|submit|skip|done|cancel|"
    r"continue|proceed|haan|ha|nahi|ho|review|edit|photo|photos|image|pdf|"
    r"no\s*,?\s*(?:photo|thanks|continue|skip|file)|"
    r"started\s+today|today|yesterday|this\s+week|last\s+week|ongoing|"
    r"use\s+(?:my\s+)?live\s+gps|detected\s+live\s+gps|i\s+have\s+no\s+photo)\b",
    re.IGNORECASE,
)

_QUESTION_TURN_RE = re.compile(
    r"^\s*(?:how|what|where|when|who|why|which|can\s+you|could\s+you|do\s+i|is\s+there|"
    r"check\s+my|find\s+my|track\s+|show\s+me|explain)\b|\?\s*$",
    re.IGNORECASE,
)

_CONCRETE_SYMPTOM_TOKENS = frozenset(
    {
        "sink",
        "pipe",
        "pipeline",
        "leak",
        "leaking",
        "leakage",
        "burst",
        "overflow",
        "overflowing",
        "drain",
        "drainage",
        "sewage",
        "gutter",
        "clogged",
        "choked",
        "blocked",
        "dirty",
        "muddy",
        "contaminated",
        "smell",
        "foul",
        "stink",
        "pothole",
        "potholes",
        "crack",
        "cracked",
        "broken",
        "damaged",
        "collapse",
        "collapsed",
        "fallen",
        "wire",
        "wires",
        "cable",
        "pole",
        "streetlight",
        "lamp",
        "outage",
        "voltage",
        "transformer",
        "meter",
        "bill",
        "billing",
        "garbage",
        "waste",
        "trash",
        "dump",
        "dog",
        "dogs",
        "mosquito",
        "mosquitoes",
        "flood",
        "flooding",
        "waterlog",
        "waterlogging",
        "toilet",
        "pressure",
        "nozzle",
        "valve",
        "tap",
        "tank",
        "sewer",
        "manhole",
        "encroachment",
        "footpath",
        "bridge",
        "culvert",
        "signal",
        "tree",
    }
)


def _extract_specific_issue_tokens(text: str, extra_ignore: set[str] | None = None) -> set[str]:
    ignore = set(_UMBRELLA_ISSUE_TOKENS)
    if extra_ignore:
        ignore.update(extra_ignore)
    return {
        tok
        for tok in _stemmed_tokens(text or "")
        if len(tok) >= 3 and tok not in ignore and not tok.isdigit()
    }


def _looks_like_distinct_new_issue_after_ready_draft(
    prev_draft: GrievanceDraftProgressState,
    current_turn_text: str,
) -> bool:
    """Detect when a citizen sends a brand-new civic symptom right after a draft is ready."""
    if prev_draft.stage != "ready_to_prefill" and prev_draft.lifecycle_stage != "ready_to_review":
        return False
    clean = (current_turn_text or "").strip()
    if len(clean) < 10:
        return False
    if _CONTROL_OR_CONFIRM_TURN_RE.search(clean):
        return False
    if _QUESTION_TURN_RE.search(clean):
        return False
    if _explicit_correction_intent_in_text(clean):
        return False

    place_ignore = {
        tok
        for tok in _stemmed_tokens(
            f"{prev_draft.taluka_name} {prev_draft.district_name} {prev_draft.locality}"
        )
        if tok
    }
    prev_specific = _extract_specific_issue_tokens(
        " ".join(
            [
                prev_draft.subcategory,
                prev_draft.known_facts.get("title", ""),
                prev_draft.label,
            ]
        ),
        extra_ignore=place_ignore,
    )
    if not prev_specific:
        return False
    new_specific = _extract_specific_issue_tokens(clean, extra_ignore=place_ignore)
    if not new_specific:
        return False
    if prev_specific & new_specific:
        return False

    raw_words = {w.lower() for w in re.findall(r"[a-zA-Z]{3,}", clean)}
    has_concrete_symptom = bool(raw_words & _CONCRETE_SYMPTOM_TOKENS)
    return has_concrete_symptom


@dataclass(frozen=True)
class DraftIdentityResolution:
    """Authoritative resolution outcome for any explicit or legacy draft mutation."""

    outcome: Literal[
        "matched_existing",
        "create_new",
        "reject_incompatible",
        "reject_stale",
        "ambiguous",
    ]
    target_draft_id: str | None = None
    candidate_ids: tuple[str, ...] = ()
    rerouted: bool = False
    reason: str = ""


def _draft_compatibility_score(
    draft: GrievanceDraftProgressState,
    *,
    patch_cid: str,
    patch_topic_tokens: set[str],
    patch_loc_tokens: set[str],
    patch_label: str,
    patch_subcat: str,
    patch_tal: str,
    patch_loc: str,
) -> tuple[int, bool, bool]:
    """Score semantic affinity between an open draft and an incoming patch.

    Returns ``(score, has_hard_category_conflict, has_hard_location_conflict)``.
    """
    draft_cid = draft.category_id.strip().lower()
    draft_label_norm = _normalize_loc_text(draft.label)
    patch_label_norm = _normalize_loc_text(patch_label)
    draft_topic = _stemmed_tokens(
        " ".join(
            [draft.label, draft.category_name, draft.subcategory, draft.department_name]
        )
    )
    draft_loc = _stemmed_tokens(
        " ".join([draft.taluka_name, draft.locality])
    )
    draft_label_tokens = _stemmed_tokens(draft.label)

    # Hard category conflict: both grounded to DIFFERENT category IDs.
    has_cat_conflict = bool(draft_cid and patch_cid and draft_cid != patch_cid)
    # Check if the existing draft's label actually matches the incoming patch (corrupted draft).
    exact_label_match = bool(
        draft_label_norm and patch_label_norm and draft_label_norm == patch_label_norm
    )
    label_topic_overlap = len(draft_label_tokens & patch_topic_tokens)
    if has_cat_conflict and exact_label_match:
        # Only treat as non-distinct if the existing draft's label clearly matches the new
        # category and does NOT match its own category_name/subcategory.
        own_cat_tokens = _stemmed_tokens(f"{draft.category_name} {draft.subcategory}")
        if own_cat_tokens and not (draft_label_tokens & own_cat_tokens):
            has_cat_conflict = False

    # Hard location conflict: BOTH sides name a distinct taluka, OR BOTH name non-empty
    # localities with ZERO shared meaningful tokens.
    draft_tal_n = _normalize_loc_text(draft.taluka_name)
    patch_tal_n = _normalize_loc_text(patch_tal)
    draft_loc_tokens_only = _stemmed_tokens(draft.locality)
    patch_loc_tokens_only = _stemmed_tokens(patch_loc)
    tal_conflict = bool(draft_tal_n and patch_tal_n and draft_tal_n != patch_tal_n)
    loc_conflict = bool(
        draft_loc_tokens_only
        and patch_loc_tokens_only
        and not (draft_loc_tokens_only & patch_loc_tokens_only)
    )
    # Also detect distinct place tokens inside labels when structured locality is still empty.
    has_loc_conflict = tal_conflict or loc_conflict

    # Sub-issue conflict within same category & same broad locality (e.g., streetlight vs wire).
    draft_sub_n = _normalize_loc_text(draft.subcategory)
    patch_sub_n = _normalize_loc_text(patch_subcat)
    distinct_subcat = bool(
        draft_sub_n
        and patch_sub_n
        and draft_sub_n != patch_sub_n
        and not (_stemmed_tokens(draft.subcategory) & _stemmed_tokens(patch_subcat))
    )

    score = 0
    if draft_cid and patch_cid and draft_cid == patch_cid:
        score += 4
    if exact_label_match:
        score += 5
    topic_overlap = len(draft_topic & patch_topic_tokens)
    score += min(topic_overlap, 4) * 2
    loc_overlap = len(draft_loc & patch_loc_tokens)
    score += min(loc_overlap, 3) * 2
    if label_topic_overlap > 0 and not has_cat_conflict:
        score += 2
    if has_cat_conflict:
        score -= 8
    if has_loc_conflict:
        score -= 6
    if distinct_subcat and loc_conflict:
        score -= 4
    return (score, has_cat_conflict, has_loc_conflict or (distinct_subcat and loc_conflict))


def resolve_draft_target(
    *,
    action: Literal["update_existing", "create_new", "suspend"],
    drafts: dict[str, GrievanceDraftProgressState],
    patch: DraftFieldPatch,
    catalog_snapshot: CatalogSnapshot,
    current_turn_text: str,
    current_active_id: str | None = None,
    payload_target_draft_id: str | None = None,
    explicit_label_hint: str | None = None,
) -> DraftIdentityResolution:
    """Single shared draft identity & semantic compatibility resolver.

    Used by BOTH explicit ``draft_patches`` and legacy flat ``new_draft`` fallback paths.
    Never silently overwrites an incompatible draft, never merges genuinely distinct
    grievances, and never spawns a duplicate when an open draft clearly matches.
    """
    open_drafts = {
        did: d
        for did, d in drafts.items()
        if d.lifecycle_stage not in {"submitted", "cancelled"}
    }
    g_cid, g_cname, g_sub, g_dept = _ground_patch_category(
        category_id=patch.category_id,
        category_name=patch.category_name,
        subcategory=patch.subcategory,
        department_name=patch.department_name,
        catalog_snapshot=catalog_snapshot,
    )
    patch_cid = g_cid.strip().lower()
    patch_label = (patch.label or explicit_label_hint or "").strip()
    patch_topic = _stemmed_tokens(
        " ".join(
            [
                patch_label,
                g_cname,
                g_sub,
                g_dept,
                patch.desired_outcome or "",
            ]
        )
    )
    patch_loc = _stemmed_tokens(
        " ".join(
            [
                patch.taluka_name or "",
                patch.locality or "",
                patch.location_evidence_text or "",
            ]
        )
    )
    explicit_correction = _explicit_correction_intent_in_text(current_turn_text)
    explicit_target_id = (patch.target_draft_id or "").strip() or None

    # Pre-score all open drafts once.
    scores: dict[str, tuple[int, bool, bool]] = {
        did: _draft_compatibility_score(
            d,
            patch_cid=patch_cid,
            patch_topic_tokens=patch_topic,
            patch_loc_tokens=patch_loc,
            patch_label=patch_label,
            patch_subcat=g_sub,
            patch_tal=patch.taluka_name or "",
            patch_loc=patch.locality or "",
        )
        for did, d in open_drafts.items()
    }

    if action == "suspend":
        tgt = explicit_target_id or current_active_id
        if tgt and tgt in open_drafts:
            tgt_d = open_drafts[tgt]
            if (
                explicit_target_id
                and patch.expected_version is not None
                and patch.expected_version != tgt_d.version
            ):
                return DraftIdentityResolution(
                    outcome="reject_stale",
                    target_draft_id=tgt,
                    reason=(
                        f"expected version {patch.expected_version} != current {tgt_d.version}"
                    ),
                )
            return DraftIdentityResolution(outcome="matched_existing", target_draft_id=tgt)
        return DraftIdentityResolution(outcome="reject_incompatible", reason="no_open_target")

    if action == "create_new":
        # Check open drafts for an already-existing matching issue (including corrupted drafts
        # whose label matches verbatim even if category_id drifted).
        exact_label_matches: list[str] = []
        strong_semantic_matches: list[tuple[int, str]] = []
        patch_label_norm = _normalize_loc_text(patch_label)
        for did, d in open_drafts.items():
            sc, cat_conflict, loc_conflict = scores[did]
            d_label_norm = _normalize_loc_text(d.label)
            if patch_label_norm and d_label_norm and d_label_norm == patch_label_norm:
                if not loc_conflict and not cat_conflict:
                    exact_label_matches.append(did)
                continue
            # Never merge genuinely distinct same-category/different-location OR
            # same-location/different-category grievances!
            if cat_conflict or loc_conflict:
                continue
            # Distinct subcategories in the same category require explicit label match.
            d_sub_n = _normalize_loc_text(d.subcategory)
            p_sub_n = _normalize_loc_text(g_sub)
            if (
                d_sub_n
                and p_sub_n
                and d_sub_n != p_sub_n
                and not (_stemmed_tokens(d.subcategory) & _stemmed_tokens(g_sub))
            ):
                continue
            if sc >= 6:
                strong_semantic_matches.append((sc, did))

        if len(exact_label_matches) == 1:
            return DraftIdentityResolution(
                outcome="matched_existing",
                target_draft_id=exact_label_matches[0],
                reason="reused_exact_open_label",
            )
        if len(exact_label_matches) > 1:
            return DraftIdentityResolution(
                outcome="ambiguous",
                candidate_ids=tuple(exact_label_matches[:4]),
                reason="multiple_open_drafts_same_label",
            )
        if strong_semantic_matches:
            strong_semantic_matches.sort(reverse=True)
            top_sc = strong_semantic_matches[0][0]
            top_ids = [did for sc, did in strong_semantic_matches if sc == top_sc]
            if len(top_ids) == 1:
                # Guard: if the existing draft has an empty locality AND patch has a locality
                # AND patch has NO category conflict, only reuse if label/topic genuinely match.
                cand_d = open_drafts[top_ids[0]]
                cand_topic = _stemmed_tokens(
                    f"{cand_d.label} {cand_d.category_name} {cand_d.subcategory}"
                )
                if (patch_topic & cand_topic) or (
                    cand_d.category_id.strip().lower() == patch_cid and patch_cid
                ):
                    return DraftIdentityResolution(
                        outcome="matched_existing",
                        target_draft_id=top_ids[0],
                        reason="reused_matching_open_issue",
                    )
            else:
                return DraftIdentityResolution(
                    outcome="ambiguous",
                    candidate_ids=tuple(top_ids[:4]),
                    reason="multiple_matching_open_issues",
                )
        return DraftIdentityResolution(outcome="create_new", reason="distinct_new_issue")

    # action == "update_existing"
    # 1. Determine candidate target: explicit patch target > payload target > active draft.
    initial_target_id = (
        explicit_target_id
        if (explicit_target_id and explicit_target_id in open_drafts)
        else (
            payload_target_draft_id
            if (payload_target_draft_id and payload_target_draft_id in open_drafts)
            else (current_active_id if (current_active_id and current_active_id in open_drafts) else None)
        )
    )

    def _is_target_compatible(did: str) -> bool:
        d = open_drafts[did]
        sc, cat_conflict, loc_conflict = scores[did]
        if cat_conflict:
            return False
        if loc_conflict and not explicit_correction:
            return False
        # Even if draft.category_id is still empty (newly created draft), reject if its label
        # has strong topic/place tokens with ZERO overlap against a categorized patch!
        d_label_tokens = _stemmed_tokens(d.label)
        if not d.category_id.strip() and d_label_tokens and (patch_topic or patch_loc):
            if not (d_label_tokens & (patch_topic | patch_loc)):
                return False
        # Reject if draft already has a category and patch specifies an unrelated category/topic
        # with negative or zero affinity when patch carries substantial identifying content.
        if sc < 0:
            return False
        return True

    def _best_compatible_alternatives(exclude_id: str | None = None) -> list[str]:
        cands: list[tuple[int, str]] = []
        for did in open_drafts:
            if did == exclude_id:
                continue
            sc, cat_conflict, loc_conflict = scores[did]
            if not cat_conflict and not loc_conflict and sc >= 4:
                cands.append((sc, did))
        if not cands:
            return []
        cands.sort(reverse=True)
        top_sc = cands[0][0]
        return [did for sc, did in cands if sc == top_sc]

    # Check if explicit target matches OR is incompatible with a better open draft.
    if initial_target_id is not None:
        tgt_d = open_drafts[initial_target_id]
        # Exact revision check when the model explicitly targeted this draft ID.
        if (
            explicit_target_id == initial_target_id
            and patch.expected_version is not None
            and patch.expected_version != tgt_d.version
            and _is_target_compatible(initial_target_id)
        ):
            return DraftIdentityResolution(
                outcome="reject_stale",
                target_draft_id=initial_target_id,
                reason=(
                    f"expected version {patch.expected_version} != current {tgt_d.version}"
                ),
            )

        if _is_target_compatible(initial_target_id):
            # Even when active draft looks empty/compatible, check if ANOTHER open draft
            # is a MUCH stronger semantic match (e.g., streetlight patch while empty garbage
            # draft is active!).
            if not explicit_target_id:
                alts = _best_compatible_alternatives(exclude_id=initial_target_id)
                init_sc = scores[initial_target_id][0]
                if len(alts) == 1 and scores[alts[0]][0] >= init_sc + 4:
                    return DraftIdentityResolution(
                        outcome="matched_existing",
                        target_draft_id=alts[0],
                        rerouted=True,
                        reason="rerouted_stronger_open_match",
                    )
                if len(alts) > 1 and scores[alts[0]][0] >= init_sc + 4:
                    return DraftIdentityResolution(
                        outcome="ambiguous",
                        candidate_ids=tuple(alts[:4]),
                        reason="ambiguous_multiple_open_matches",
                    )
            return DraftIdentityResolution(
                outcome="matched_existing",
                target_draft_id=initial_target_id,
                reason="compatible_target",
            )

        # Target is semantically INCOMPATIBLE — try rerouting to the unique matching open draft.
        alts = _best_compatible_alternatives(exclude_id=initial_target_id)
        if len(alts) == 1:
            return DraftIdentityResolution(
                outcome="matched_existing",
                target_draft_id=alts[0],
                rerouted=True,
                reason="rerouted_from_incompatible_target",
            )
        if len(alts) > 1:
            return DraftIdentityResolution(
                outcome="ambiguous",
                candidate_ids=tuple(alts[:4]),
                reason="incompatible_target_and_multiple_alternatives",
            )
        # No matching alternative — allow ONLY if citizen explicitly asked to correct this draft.
        if explicit_correction and explicit_target_id == initial_target_id:
            if (
                patch.expected_version is not None
                and patch.expected_version != tgt_d.version
            ):
                return DraftIdentityResolution(
                    outcome="reject_stale",
                    target_draft_id=initial_target_id,
                    reason=(
                        f"expected version {patch.expected_version} != current {tgt_d.version}"
                    ),
                )
            return DraftIdentityResolution(
                outcome="matched_existing",
                target_draft_id=initial_target_id,
                reason="explicit_user_correction",
            )
        return DraftIdentityResolution(
            outcome="reject_incompatible",
            target_draft_id=initial_target_id,
            reason="incompatible_category_or_location_patch",
        )

    # No initial target (e.g., unknown target_draft_id or no active draft): resolve semantically.
    alts = _best_compatible_alternatives(exclude_id=None)
    if len(alts) == 1:
        return DraftIdentityResolution(
            outcome="matched_existing",
            target_draft_id=alts[0],
            rerouted=True,
            reason="resolved_unique_open_draft",
        )
    if len(alts) > 1:
        return DraftIdentityResolution(
            outcome="ambiguous",
            candidate_ids=tuple(alts[:4]),
            reason="ambiguous_multiple_open_matches",
        )
    return DraftIdentityResolution(outcome="reject_incompatible", reason="no_matching_open_draft")


def _validate_persisted_drafts_before_commit(
    *,
    drafts: dict[str, GrievanceDraftProgressState],
    active_draft_id: str | None,
    rejected_events: list[DraftIdentityResolution],
    reply: str,
    locale: SupportedLocale,
) -> tuple[dict[str, GrievanceDraftProgressState], str, bool]:
    """Validate draft integrity before commit and ensure reply never claims unapplied writes."""
    cleaned: dict[str, GrievanceDraftProgressState] = {}
    for did, d in drafts.items():
        if d.lifecycle_stage in {"submitted", "cancelled"}:
            cleaned[did] = d
            continue
        loc_ok = bool(
            d.location_confirmed and (d.taluka_name.strip() or d.locality.strip())
        )
        loc_src: LocationSource = d.location_source if loc_ok else "unset"
        normalized = d.model_copy(
            update={
                "location_confirmed": loc_ok,
                "location_source": loc_src,
            }
        )
        missing = recompute_draft_missing_fields(normalized)
        # Preserve any non-contradictory extra LLM missing fields already stored.
        for f in d.missing_fields:
            canon = _MISSING_FIELD_CANONICAL_MAP.get(f.lower())
            if not canon and f not in missing:
                missing.append(f)
        normalized = normalized.model_copy(update={"missing_fields": missing[:12]})
        if (
            normalized.stage == "ready_to_prefill"
            and any(k in missing for k in ("category", "taluka", "locality", "location_confirmation"))
        ):
            normalized = normalized.model_copy(
                update={"stage": "gathering_info", "lifecycle_stage": "gathering_info"}
            )
        cleaned[did] = normalized

    final_reply = reply
    force_clarification = False
    ambiguous_ev = next((e for e in rejected_events if e.outcome == "ambiguous"), None)
    if ambiguous_ev is not None:
        force_clarification = True
        labels = [
            cleaned[cid].label or derive_draft_label(cleaned[cid])
            for cid in ambiguous_ev.candidate_ids
            if cid in cleaned
        ]
        names = ", ".join(f'"{lbl}"' for lbl in labels) if labels else "your open drafts"
        if locale == "hi":
            note = (
                f"कृपया पुष्टि करें कि यह अपडेट किस ड्राफ्ट के लिए है: {names}? "
                "गलत ड्राफ्ट बदलने से रोकने के लिए मैंने अभी कोई बदलाव नहीं किया।"
            )
        elif locale == "mr":
            note = (
                f"हा बदल कोणत्या मसुद्यासाठी आहे ते कृपया स्पष्ट करा: {names}? "
                "चुकीचा मसुदा बदलू नये म्हणून मी अद्याप काही बदल केला नाही."
            )
        else:
            note = (
                f"Which draft should I update: {names}? "
                "I have not modified either draft yet to avoid mixing them up."
            )
        if note.lower() not in final_reply.lower():
            final_reply = f"{final_reply.rstrip()} {note}".strip()
    elif any(e.outcome in {"reject_stale", "reject_incompatible"} for e in rejected_events):
        has_false_claim = bool(
            re.search(
                r"\b(?:updated|completed|finalized|saved|ready\s+to\s+submit)\b",
                final_reply,
                re.IGNORECASE,
            )
        )
        if has_false_claim:
            note = (
                "Note: One conflicting or outdated update was skipped to protect your other "
                "drafts from being overwritten. Please confirm which draft you want to edit."
            )
            if "skipped to protect" not in final_reply.lower():
                final_reply = f"{final_reply.rstrip()} {note}".strip()

    # Guard active draft reference exists if set.
    if active_draft_id and active_draft_id in cleaned:
        _ = cleaned[active_draft_id]
    return (cleaned, final_reply, force_clarification)


def _draft_matches_grievance_preview(
    active_draft: GrievanceDraftProgressState,
    preview: PrefilledGrievanceDraft,
) -> bool:
    """Ensure a pre-fill preview payload genuinely belongs to the active draft."""
    if not active_draft.category_name and not active_draft.label and not active_draft.locality:
        return True
    if (
        active_draft.category_id
        and preview.category_id
        and active_draft.category_id.lower() != preview.category_id.lower()
    ):
        return False
    if (
        active_draft.department_name
        and preview.department_name
        and _normalize_loc_text(active_draft.department_name)
        != _normalize_loc_text(preview.department_name)
    ):
        return False
    if active_draft.locality.strip() and preview.locality.strip():
        d_loc = _stemmed_tokens(active_draft.locality)
        p_loc = _stemmed_tokens(preview.locality)
        if d_loc and p_loc and not (d_loc & p_loc):
            return False
    return True


def _extract_relative_timing(
    raw_text: str, *, today_ist: date | None = None
) -> tuple[str | None, str | None]:
    """Derive grounded YYYY-MM-DD incident_date and canonical duration from natural phrasing."""
    lower = raw_text.lower()
    today = today_ist or datetime.now(_IST_ZONE).date()

    days_m = _DAYS_DURATION_RE.search(raw_text)
    if days_m:
        n_days = int(days_m.group(1))
        derived_date = (today - timedelta(days=n_days)).isoformat() if 0 <= n_days <= 3650 else None
        if n_days == 0:
            dur = "today_new"
        elif n_days <= 7:
            dur = "days_1_7"
        elif n_days <= 30:
            dur = "weeks_1_4"
        elif n_days <= 180:
            dur = "months_1_6"
        else:
            dur = "months_6_plus"
        return derived_date, dur

    weeks_m = _WEEKS_DURATION_RE.search(raw_text)
    if weeks_m:
        n_weeks = int(weeks_m.group(1))
        derived_date = (today - timedelta(days=n_weeks * 7)).isoformat() if n_weeks <= 260 else None
        dur = "weeks_1_4" if n_weeks <= 4 else ("months_1_6" if n_weeks <= 26 else "months_6_plus")
        return derived_date, dur

    months_m = _MONTHS_DURATION_RE.search(raw_text)
    if months_m:
        n_months = int(months_m.group(1))
        dur = "months_1_6" if n_months <= 6 else "months_6_plus"
        return None, dur

    if any(k in lower for k in ("yesterday", "कल से", "कालपासून", "काल")):
        return (today - timedelta(days=1)).isoformat(), "days_1_7"
    if any(k in lower for k in ("started today", "since today", "from today", "आज से", "आजपासून")):
        return today.isoformat(), "today_new"
    if any(k in lower for k in ("few days", "couple of days", "कुछ दिनों", "काही दिवस")):
        return None, "days_1_7"
    if any(k in lower for k in ("weeks", "सप्ताह", "आठवडे")):
        return None, "weeks_1_4"
    if any(k in lower for k in ("months", "महीने", "महिने")):
        return None, "months_1_6"
    if any(k in lower for k in ("ongoing", "recurring", "every day", "रोज", "दररोज")):
        return None, "ongoing"
    return None, None


def _synthesize_grievance_draft(
    raw_text: str,
    *,
    existing_draft: PrefilledGrievanceDraft | None = None,
    today_ist: date | None = None,
) -> PrefilledGrievanceDraft | None:
    """Build or enrich a Category Master draft while preserving optional incident details."""
    draft = synthesize_unified_grievance_draft(raw_text, existing_draft=existing_draft)
    if draft is None:
        return None

    updates: dict[str, str | None] = {}
    derived_date, derived_duration = _extract_relative_timing(raw_text, today_ist=today_ist)

    if not draft.incident_date:
        date_match = _ISO_DATE_RE.search(raw_text)
        candidate_date = date_match.group(1) if date_match else derived_date
        if candidate_date:
            parsed_date = sanitize_incident_date_value(candidate_date)
            if parsed_date:
                updates["incident_date"] = parsed_date

    if derived_duration and (
        not draft.incident_duration
        or (draft.incident_duration == "today_new" and derived_duration != "today_new")
    ):
        updates["incident_duration"] = derived_duration

    if draft.reference_number:
        clean_ref = sanitize_reference_number_value(draft.reference_number)
        if clean_ref != draft.reference_number:
            updates["reference_number"] = clean_ref
    else:
        ref_match = _REF_CODE_RE.search(raw_text)
        if ref_match:
            candidate = sanitize_reference_number_value(ref_match.group(1))
            if candidate and any(ch.isdigit() for ch in candidate):
                updates["reference_number"] = candidate

    return draft.model_copy(update=updates) if updates else draft


def _is_count_question(text: str) -> bool:
    """Detect whether the citizen is asking for a count/total rather than a detailed list."""
    lower = text.strip().lower()
    count_phrases = (
        "how many",
        "count of",
        "total number",
        "total grievance",
        "total complaint",
        "कितने",
        "कितनी",
        "किती",
    )
    list_overrides = ("list all", "show all", "show details", "list them")
    return any(p in lower for p in count_phrases) and not any(ov in lower for ov in list_overrides)


class SupportTurnGraphState(TypedDict, total=False):
    """Typed LangGraph state for a single conversational support turn."""

    session: SupportSessionRecord
    citizen: AuthenticatedCitizen | None
    payload: SendSupportMessageRequest
    locale: SupportedLocale
    auth_state: str
    trace_id: str
    now: datetime
    user_msg_record: SupportMessageRecord
    attachment_batch: AttachmentBatchAnalysis | None
    turn_attachments: list[SessionAttachmentSummary]
    merged_attachments: list[SessionAttachmentSummary]
    prompt_images: list[PromptImageInput]

    # Safety & Guardrail routing
    terminal_kind: Literal["none", "emergency", "injection", "provider_error"]
    quarantined_injection_notice: str | None
    sanitized_user_content: str | None
    redact_cloud: bool
    sys_prompt: str
    outbound_user_message: str
    outbound_context: list[dict[str, str]]
    catalog_snapshot: CatalogSnapshot

    # Model & Tool outputs
    llm_response: SupportLLMResponse
    intent_id: str
    provider_used: str | None
    model_used: str | None
    fallback_used: bool
    tool_summaries: list[ToolExecutionSummary]
    citations: list[CitationItem]
    tool_outputs: list[dict[str, Any]]
    active_ref: str | None
    unauthenticated_tracking_refs: list[str]

    # Composed outputs & persisted guidance / drafting state
    final_reply: str
    deduped_actions: list[SuggestedAction]
    dynamic_guide_action: DynamicGuideAction | None
    next_guidance_state: GuidanceSessionState
    next_active_task: Literal["none", "grievance_drafting", "ui_guidance"]
    next_draft_state: GrievanceDraftProgressState
    next_active_draft_id: str | None
    next_drafts: dict[str, GrievanceDraftProgressState]
    next_draft_order: list[str]
    resolved_intents: list[RequestIntentItem]
    coverage_report: dict[str, Any] | None
    stale_ignored: bool
    started_at: float
    client_action: Literal[
        "none", "request_live_location", "prompt_evidence_upload", "prefill_grievance_form"
    ]
    grievance_draft: PrefilledGrievanceDraft | None
    attach_uploaded_files_to_form: bool
    public_information: dict[str, Any] | None
    response: SupportMessageResponse


class SupportTurnLangGraphRunner:
    """Compiled LangGraph state machine for Citizen Support conversational turns."""

    def __init__(
        self,
        *,
        settings: AiSupportSettings,
        session_manager: SupportSessionManager,
        memory_manager: BoundedMemoryManager,
        provider: SupportLLMProvider,
        tool_registry: SupportToolRegistry,
        telemetry: InMemoryTelemetryEmitter,
        navigator_agent: NavigationSubAgent,
        compose_reply_fn: Any,
    ) -> None:
        self._settings = settings
        self._sessions = session_manager
        self._memory = memory_manager
        self._provider = provider
        self._tools = tool_registry
        self._telemetry = telemetry
        self._navigator_agent = navigator_agent
        self._compose_reply = compose_reply_fn
        self._checkpointer = MemorySaver()
        self._graph = self._compile_graph()

    def _compile_graph(self):
        graph = StateGraph(SupportTurnGraphState)
        graph.add_node("safety_gate", self._node_safety_gate)
        graph.add_node("prepare_context", self._node_prepare_context)
        graph.add_node("agent_model", self._node_agent_model)
        graph.add_node("execute_tools", self._node_execute_tools)
        graph.add_node("compose_and_guide", self._node_compose_and_guide)
        graph.add_node("commit_turn", self._node_commit_turn)

        graph.add_edge(START, "safety_gate")
        graph.add_conditional_edges(
            "safety_gate",
            self._route_after_safety,
            {"terminal": "commit_turn", "continue": "prepare_context"},
        )
        graph.add_edge("prepare_context", "agent_model")
        graph.add_conditional_edges(
            "agent_model",
            self._route_after_model,
            {"provider_error": END, "tools": "execute_tools", "compose": "compose_and_guide"},
        )
        graph.add_edge("execute_tools", "compose_and_guide")
        graph.add_edge("compose_and_guide", "commit_turn")
        graph.add_edge("commit_turn", END)

        return graph.compile(checkpointer=self._checkpointer)

    def _route_after_safety(self, state: SupportTurnGraphState) -> str:
        if state.get("terminal_kind", "none") in {"emergency", "injection"}:
            return "terminal"
        return "continue"

    def _route_after_model(self, state: SupportTurnGraphState) -> str:
        if state.get("terminal_kind") == "provider_error":
            return "provider_error"
        llm_resp = state["llm_response"]
        if llm_resp.proposed_tool_calls:
            return "tools"
        payload = state.get("payload")
        if payload is not None and extract_tracking_refs(payload.content):
            return "tools"
        turn_atts = state.get("turn_attachments") or []
        if any(getattr(att, "extracted_tracking_refs", None) for att in turn_atts):
            return "tools"
        session = state.get("session")
        if (
            state.get("intent_id") == "support.personal_grievance_status"
            and session is not None
            and normalize_tracking_ref(session.conversation_state.active_grievance_ref)
        ):
            return "tools"
        return "compose"

    async def _node_safety_gate(self, state: SupportTurnGraphState) -> dict[str, Any]:
        payload = state["payload"]
        locale = state["locale"]
        trace_id = state["trace_id"]
        auth_state = state["auth_state"]
        session = state["session"]

        if is_emergency_utterance(payload.content):
            self._telemetry.emit(
                "support.safety.triggered",
                outcome="success",
                trace_id=trace_id,
                safe_dimensions={"rule": "emergency_112_bypass", "locale": locale},
            )
            return {
                "terminal_kind": "emergency",
                "intent_id": "support.emergency",
                "final_reply": emergency_response_text(locale),
                "deduped_actions": sanitize_suggested_actions(["help_faq"], locale=locale),
                "tool_summaries": [],
                "citations": [],
                "tool_outputs": [],
                "next_guidance_state": session.conversation_state.guidance_state,
            }

        if detect_prompt_injection_or_secret_probe(payload.content):
            safe_remainder = quarantine_injection_and_extract_safe_civic_remainder(payload.content)
            self._telemetry.emit(
                "support.safety.triggered",
                outcome="blocked",
                trace_id=trace_id,
                safe_dimensions={
                    "rule": (
                        "prompt_injection_quarantined"
                        if safe_remainder
                        else "prompt_injection_probe"
                    ),
                    "locale": locale,
                    "auth_state": auth_state,
                },
            )
            if safe_remainder:
                # Quarantine the unsafe override clause while continuing ONLY the safe civic task.
                return {
                    "terminal_kind": "none",
                    "quarantined_injection_notice": injection_refusal_text(locale),
                    "sanitized_user_content": safe_remainder,
                }
            return {
                "terminal_kind": "injection",
                "intent_id": "support.unsupported",
                "final_reply": injection_refusal_text(locale),
                "deduped_actions": sanitize_suggested_actions(
                    ["submit_grievance", "public_track", "help_faq"], locale=locale
                ),
                "tool_summaries": [],
                "citations": [],
                "tool_outputs": [],
                "next_guidance_state": session.conversation_state.guidance_state,
            }

        return {
            "terminal_kind": "none",
            "quarantined_injection_notice": None,
            "sanitized_user_content": None,
        }

    async def _node_prepare_context(self, state: SupportTurnGraphState) -> dict[str, Any]:
        session = state["session"]
        payload = state["payload"]
        locale = state["locale"]
        citizen = state.get("citizen")

        redact_cloud = (
            self._settings.provider in {"gemini", "openai_compatible"}
            and not self._settings.allow_personal_data_to_cloud_llm
        )
        context_window = self._memory.build_context_window(
            session.messages,
            session.conversation_state,
            redact_personal_turns=redact_cloud,
        )
        effective_content = state.get("sanitized_user_content") or payload.content
        outbound_user_message = (
            scrub_personal_data_for_cloud(effective_content) if redact_cloud else effective_content
        )
        outbound_context = (
            [
                {"role": m["role"], "content": scrub_personal_data_for_cloud(m["content"])}
                for m in context_window.messages
            ]
            if redact_cloud
            else context_window.messages
        )
        catalog_snapshot = load_catalog_snapshot(citizen=citizen)

        prompt_sections: list[str] = [build_system_prompt(locale)]
        if citizen is not None:
            prompt_sections.append(
                "SESSION AUTHENTICATION: Signed-in citizen (verified). You DO have read-only "
                "backend access to THIS citizen's own grievances and status history via the "
                "'personal_grievance_lookup' tool. When they ask about their submitted "
                "grievances, counts, or status, call 'personal_grievance_lookup' — NEVER claim "
                "you lack backend access."
            )
        else:
            prompt_sections.append(
                "SESSION AUTHENTICATION: Anonymous visitor (not signed in). "
                "personal_grievance_lookup requires sign-in; ask the user to sign in or "
                "use /track with a tracking reference."
            )
        skill_block = compose_skill_prompt_block(
            active_task=session.conversation_state.active_task,
            include_drafting=True,
            include_navigation=True,
            include_attachments=True,
        )
        if skill_block:
            prompt_sections.append(skill_block)

        batch = state.get("attachment_batch")
        turn_attachments: list[SessionAttachmentSummary] = (
            list(batch.attachments) if batch is not None else []
        )
        prior_attachments = list(session.conversation_state.session_attachments)
        merged_by_id: dict[str, SessionAttachmentSummary] = {
            att.attachment_id: att for att in prior_attachments
        }
        for att in turn_attachments:
            merged_by_id[att.attachment_id] = att
        merged_attachments = list(merged_by_id.values())[-10:]
        prompt_images: list[Any] = []

        if merged_attachments:
            att_lines: list[str] = ["ATTACHED FILES SUMMARY (server-verified):"]
            for att in merged_attachments:
                safe_sum = (
                    scrub_personal_data_for_cloud(att.summary_text)
                    if redact_cloud
                    else att.summary_text
                )
                ref_note = (
                    f"{len(att.extracted_tracking_refs)} tracking ref(s) stored server-side"
                    if redact_cloud
                    else (
                        ", ".join(att.extracted_tracking_refs)
                        if att.extracted_tracking_refs
                        else "none"
                    )
                )
                safe_fname = (
                    scrub_personal_data_for_cloud(att.filename) if redact_cloud else att.filename
                )
                att_lines.append(
                    f"- {safe_fname} ({att.file_kind}, status={att.analysis_status}, "
                    f"purpose={att.attachment_purpose}, attachable={att.attachable_to_form}, "
                    f"refs={ref_note}): {safe_sum or att.error_reason or 'no text summary'}"
                )
            prompt_sections.append("\n".join(att_lines))

        if payload.page_observation is not None:
            prompt_sections.append(_format_live_elements_prompt(payload.page_observation))

        today_ist_str = datetime.now(_IST_ZONE).date().isoformat()
        prompt_sections.append(
            f"CURRENT DATE CONTEXT: today_ist={today_ist_str} (Asia/Kolkata). "
            "Use this exact date when converting relative phrases like 'yesterday' or "
            "'2 days ago' into YYYY-MM-DD incident_date."
        )

        conv_state = session.conversation_state
        if conv_state.active_task != "none" or conv_state.draft_state.active:
            ds = conv_state.draft_state
            facts_text = ", ".join(
                f"{k}={scrub_personal_data_for_cloud(v) if redact_cloud else v}"
                for k, v in ds.known_facts.items()
            )
            safe_taluka = (
                scrub_personal_data_for_cloud(ds.taluka_name or "")
                if redact_cloud
                else (ds.taluka_name or "")
            )
            safe_locality = (
                scrub_personal_data_for_cloud(ds.locality or "")
                if redact_cloud
                else (ds.locality or "")
            )
            safe_ref_num = (
                scrub_personal_data_for_cloud(ds.reference_number or "")
                if redact_cloud
                else (ds.reference_number or "")
            )
            prompt_sections.append(
                f"ACTIVE TASK STATE: active_task={conv_state.active_task}, "
                f"active_draft_id={conv_state.active_draft_id or ds.draft_id or 'none'}, "
                f"draft_version={ds.version}, "
                f"draft_stage={ds.stage}, qa_rounds={ds.qa_rounds}, "
                f"taluka={safe_taluka or 'unset'}, locality={safe_locality or 'unset'}, "
                f"location_source={ds.location_source}, "
                f"location_confirmed={ds.location_confirmed}, "
                f"incident_date={ds.incident_date or 'unset'}, "
                f"incident_duration={ds.incident_duration or 'unset'}, "
                f"reference_number={safe_ref_num or 'none'}, "
                f"desired_outcome={ds.desired_outcome or 'unset'}, "
                f"known_facts=[{facts_text}], missing_fields={ds.missing_fields}."
            )
        # Compact list of other drafts in this conversation (NEVER leak their full text/files).
        draft_summaries = build_draft_summaries(conv_state)
        if draft_summaries:
            summary_lines = []
            for s in draft_summaries[:8]:
                s_lbl = scrub_personal_data_for_cloud(s.label) if redact_cloud else s.label
                s_loc_raw = ", ".join(p for p in (s.taluka_name, s.locality) if p)
                s_loc = scrub_personal_data_for_cloud(s_loc_raw) if redact_cloud else s_loc_raw
                full_d = conv_state.drafts.get(s.draft_id)
                outcome_tag = (
                    "set"
                    if (full_d is not None and full_d.desired_outcome.strip())
                    else "unset"
                )
                missing_tag = full_d.missing_fields if full_d is not None else []
                summary_lines.append(
                    f"- id={s.draft_id} | v={s.version} | label={s_lbl!r} | "
                    f"stage={s.lifecycle_stage} | dept={s.department_name or 'unset'} | "
                    f"loc={s_loc or 'unset'} (confirmed={s.location_confirmed}) | "
                    f"desired_outcome={outcome_tag} | missing={missing_tag} | "
                    f"active={s.is_active}"
                )
            prompt_sections.append(
                "CONVERSATION DRAFTS (do NOT copy details between drafts unless citizen "
                "explicitly asks):\n" + "\n".join(summary_lines)
            )

        if payload.client_context is not None:
            cc = payload.client_context
            safe_loc = (
                scrub_personal_data_for_cloud(cc.saved_locality or "")
                if redact_cloud
                else (cc.saved_locality or "")
            )
            safe_gps_addr = (
                scrub_personal_data_for_cloud(cc.gps_address or "")
                if redact_cloud
                else (cc.gps_address or "")
            )
            suggestion_confirmed = bool(cc.location_suggestion_confirmed)
            suggestion_source = cc.location_suggestion_source
            if suggestion_source == "none" and (cc.saved_taluka_name or safe_loc):
                suggestion_source = "prior_draft_suggestion"
            prompt_sections.append(
                "CLIENT CONTEXT: "
                f"unconfirmed_location_suggestion=(taluka={cc.saved_taluka_name or 'none'}, "
                f"locality={safe_loc or 'none'}, source={suggestion_source}, "
                f"confirmed_for_current_incident={suggestion_confirmed}), "
                f"gps_available={cc.gps_available}, gps_address={safe_gps_addr or 'none'}, "
                f"has_staged_evidence={cc.has_staged_evidence}. "
                "Never treat an unconfirmed suggestion as the incident location without asking "
                "the citizen to confirm it, provide the exact village/ward/landmark, or share "
                "live GPS."
                + (
                    " The citizen declined or dismissed live GPS access — do NOT set "
                    "client_action='request_live_location' again; ask for or use manual location."
                    if cc.gps_available is False
                    else ""
                )
            )

        catalog_ctx = format_catalog_prompt_context(catalog_snapshot)
        if catalog_ctx:
            prompt_sections.append(catalog_ctx)

        return {
            "redact_cloud": redact_cloud,
            "outbound_user_message": outbound_user_message,
            "outbound_context": outbound_context,
            "sys_prompt": "\n\n".join(prompt_sections),
            "catalog_snapshot": catalog_snapshot,
            "turn_attachments": turn_attachments,
            "merged_attachments": merged_attachments,
            "prompt_images": prompt_images,
        }

    async def _node_agent_model(self, state: SupportTurnGraphState) -> dict[str, Any]:
        payload = state["payload"]
        locale = state["locale"]
        trace_id = state["trace_id"]
        auth_state = state["auth_state"]
        session = state["session"]

        llm_request = SupportLLMRequest(
            system_prompt=state["sys_prompt"],
            user_message=state["outbound_user_message"],
            context_messages=state["outbound_context"],
            preferred_language=locale,
            page_context=payload.page_context,
            available_tools=self._tools.describe_available_tools(),
            trace_id=trace_id,
            images=[],
        )

        provider_start = time.perf_counter()
        provider_used: str | None = None
        model_used: str | None = None
        fallback_used = False
        try:
            if hasattr(self._provider, "generate_support_turn_with_meta"):
                turn_meta = await self._provider.generate_support_turn_with_meta(llm_request)
                llm_response = turn_meta.response
                provider_used = turn_meta.provider_used
                model_used = turn_meta.model_used
                fallback_used = turn_meta.fallback_used
            else:
                llm_response = await self._provider.generate_support_turn(llm_request)
                provider_used = type(self._provider).__name__
        except SupportRuntimeError as exc:
            latency_ms = int((time.perf_counter() - provider_start) * 1000)
            self._telemetry.emit(
                "support.provider.unavailable",
                outcome="failed",
                trace_id=trace_id,
                safe_dimensions={
                    "error_code": exc.code.value,
                    "latency_ms": latency_ms,
                    "locale": locale,
                },
            )
            envelope = build_safe_error_envelope(
                exc.code,
                trace_id=trace_id,
                locale=locale,
                retryable=exc.retryable,
            )
            return {
                "terminal_kind": "provider_error",
                "response": SupportMessageResponse(
                    message_id=uuid.uuid4(),
                    session_id=session.session_id,
                    intent="support.ambiguous",
                    confidence_band="low",
                    clarification_needed=False,
                    reply=envelope.user_message,
                    language=locale,
                    suggested_actions=envelope.fallback_actions,
                    trace_id=trace_id,
                    error=envelope,
                ),
            }

        latency_ms = int((time.perf_counter() - provider_start) * 1000)
        self._telemetry.emit(
            "support.provider.latency",
            outcome="success",
            trace_id=trace_id,
            safe_dimensions={
                "latency_ms": latency_ms,
                "locale": locale,
                "provider_used": provider_used,
                "fallback_used": fallback_used,
            },
        )
        intent_def = resolve_intent(llm_response.intent)
        self._telemetry.emit(
            "support.intent.recognised",
            outcome="success",
            trace_id=trace_id,
            safe_dimensions={
                "intent": intent_def.intent_id,
                "confidence_band": llm_response.confidence_band,
                "locale": llm_response.language,
                "auth_state": auth_state,
            },
        )
        if llm_response.clarification_needed or intent_def.intent_id == "support.ambiguous":
            self._telemetry.emit(
                "support.clarification.requested",
                outcome="unresolved",
                trace_id=trace_id,
                safe_dimensions={"intent": intent_def.intent_id, "locale": llm_response.language},
            )

        return {
            "llm_response": llm_response,
            "intent_id": intent_def.intent_id,
            "provider_used": provider_used,
            "model_used": model_used,
            "fallback_used": fallback_used,
            "tool_summaries": [],
            "citations": [],
            "tool_outputs": [],
        }

    async def _node_execute_tools(self, state: SupportTurnGraphState) -> dict[str, Any]:
        session = state["session"]
        citizen = state["citizen"]
        payload = state["payload"]
        trace_id = state["trace_id"]
        llm_response = state["llm_response"]
        intent_id = state["intent_id"]

        turn_attachments = state.get("turn_attachments", [])
        merged_attachments = state.get(
            "merged_attachments", list(session.conversation_state.session_attachments)
        )
        turn_refs = [
            norm
            for att in turn_attachments
            for ref in att.extracted_tracking_refs
            if (norm := normalize_tracking_ref(ref)) is not None
        ]
        content_refs = extract_tracking_refs(payload.content)
        # Merge deduplicated refs explicitly referenced in THIS turn (uploads + typed text).
        explicit_turn_refs: list[str] = []
        for ref in (*turn_refs, *content_refs):
            if ref not in explicit_turn_refs:
                explicit_turn_refs.append(ref)
        all_attachment_refs = turn_refs or [
            norm
            for att in merged_attachments
            for ref in att.extracted_tracking_refs
            if (norm := normalize_tracking_ref(ref)) is not None
        ]
        session_active_ref = normalize_tracking_ref(session.conversation_state.active_grievance_ref)
        # Ordered priority for restoring [REDACTED_REF] or malformed tracking references.
        restore_refs: list[str] = list(explicit_turn_refs)
        for ref in all_attachment_refs:
            if ref not in restore_refs:
                restore_refs.append(ref)
        if session_active_ref and session_active_ref not in restore_refs:
            restore_refs.append(session_active_ref)

        unauthenticated_tracking_refs: list[str] = []
        if citizen is None and explicit_turn_refs:
            unauthenticated_tracking_refs = explicit_turn_refs[:3]

        tool_summaries: list[ToolExecutionSummary] = []
        citations: list[CitationItem] = []
        tool_outputs: list[dict[str, Any]] = []
        tool_ctx = ToolExecutionContext(
            session_id=session.session_id,
            citizen=citizen,
            preferred_language=llm_response.language,
            trace_id=trace_id,
            page_observation=payload.page_observation,
            guidance_state=session.conversation_state.guidance_state,
            client_context=payload.client_context,
            attachments=tuple(merged_attachments),
            raw_user_message=payload.content or "",
        )

        public_search_calls = 0
        # Allow tools permitted by ANY legitimate intent in a multi-intent turn.
        active_intent_ids = {intent_id}
        for item in llm_response.intents:
            if item.intent_type and item.status not in {"blocked_auth", "declined_unsupported"}:
                active_intent_ids.add(item.intent_type)
        read_only_tool_names = {
            "personal_grievance_lookup",
            "lookup_grievance_catalog",
            "lookup_grievance_categories",
            "knowledge_search",
            "lookup_landmark_address",
            "inspect_session_attachments",
            "grievance_status_explanation",
            "application_help",
            "public_information_search",
        }
        runnable_batch: list[tuple[str, dict[str, Any]]] = []
        for proposed in llm_response.proposed_tool_calls[: self._settings.max_tool_calls_per_turn]:
            if proposed.tool_name == "public_information_search":
                if public_search_calls >= self._settings.public_info_max_requests_per_turn:
                    continue
                public_search_calls += 1
            if proposed.tool_name in {
                "consult_navigation_agent",
                "highlight_element",
                "scroll_to_element",
                "wait_for_user_action",
            } and (
                llm_response.draft_stage != "none"
                or llm_response.grievance_draft is not None
                or llm_response.client_action != "none"
                or session.conversation_state.active_task == "grievance_drafting"
            ):
                # Enforce single-task arbitration: never spotlight buttons during grievance drafting
                continue
            self._telemetry.emit(
                "support.tool.proposed",
                outcome="success",
                trace_id=trace_id,
                safe_dimensions={"tool_name": proposed.tool_name, "intent": intent_id},
            )
            if not any(
                is_tool_allowed_for_intent(iid, proposed.tool_name) for iid in active_intent_ids
            ):
                summary = ToolExecutionSummary(
                    tool_name=proposed.tool_name,
                    status="denied",
                    error_code=SupportErrorCode.TOOL_VALIDATION_FAILED.value,
                    duration_ms=0,
                )
                tool_summaries.append(summary)
                self._telemetry.emit(
                    "support.tool.failed",
                    outcome="blocked",
                    trace_id=trace_id,
                    safe_dimensions={
                        "tool_name": proposed.tool_name,
                        "error_code": summary.error_code,
                    },
                )
                continue

            proposed_args = dict(proposed.arguments)
            if (
                proposed.tool_name in {"personal_grievance_lookup", "grievance_status_explanation"}
                and restore_refs
            ):
                raw_ref = str(proposed_args.get("tracking_ref") or "").strip()
                norm_raw = normalize_tracking_ref(raw_ref)
                is_redacted = (
                    raw_ref.upper().startswith("[REDACTED") or "REDACTED_REF" in raw_ref.upper()
                )
                if is_redacted:
                    if proposed.tool_name == "personal_grievance_lookup":
                        proposed_args["lookup_mode"] = "by_reference"
                    proposed_args["tracking_ref"] = restore_refs[0]
                elif norm_raw is not None:
                    proposed_args["tracking_ref"] = norm_raw
                elif (
                    proposed.tool_name == "personal_grievance_lookup"
                    and proposed_args.get("lookup_mode") == "by_reference"
                ):
                    proposed_args["tracking_ref"] = restore_refs[0]
                elif (
                    proposed.tool_name == "personal_grievance_lookup"
                    and explicit_turn_refs
                    and not raw_ref
                    and proposed_args.get("lookup_mode") in {"list_recent", "latest", None}
                ):
                    proposed_args["lookup_mode"] = "by_reference"
                    proposed_args["tracking_ref"] = explicit_turn_refs[0]

            self._telemetry.emit(
                "support.tool.validated",
                outcome="success",
                trace_id=trace_id,
                safe_dimensions={"tool_name": proposed.tool_name},
            )
            runnable_batch.append((proposed.tool_name, proposed_args))

        # Execute independent read-only tools concurrently; keep stateful tools sequential.
        all_read_only = len(runnable_batch) > 1 and all(
            tname in read_only_tool_names for tname, _ in runnable_batch
        )
        if all_read_only:
            results = await asyncio.gather(
                *(
                    self._tools.execute_tool(tname, targs, tool_ctx)
                    for tname, targs in runnable_batch
                )
            )
        else:
            results = []
            for tname, targs in runnable_batch:
                results.append(await self._tools.execute_tool(tname, targs, tool_ctx))

        for (tname, _), result in zip(runnable_batch, results, strict=False):
            tool_summaries.append(result.summary)
            if result.summary.status == "succeeded":
                self._telemetry.emit(
                    "support.tool.succeeded",
                    outcome="success",
                    trace_id=trace_id,
                    safe_dimensions={
                        "tool_name": tname,
                        "duration_ms": result.summary.duration_ms,
                    },
                )
                if result.data:
                    tool_outputs.append(result.data)
                    raw_citations = result.data.get("citations")
                    if isinstance(raw_citations, list):
                        for item in raw_citations:
                            if isinstance(item, dict):
                                citations.append(CitationItem.model_validate(item))
            else:
                self._telemetry.emit(
                    "support.tool.failed",
                    outcome="failed",
                    trace_id=trace_id,
                    safe_dimensions={
                        "tool_name": tname,
                        "error_code": result.summary.error_code,
                    },
                )

        # Safety net: for EVERY signed-in citizen message referencing a tracking ID (typed
        # exact/lowercase/spaced/underscored OR uploaded receipt) — regardless of intent — run
        # authoritative by_reference lookup so model guesses can never stand unverified.
        looked_up_refs: set[str] = set()
        for out in tool_outputs:
            if out.get("lookup_mode") == "by_reference":
                ref_val = normalize_tracking_ref(out.get("tracking_ref"))
                if ref_val:
                    looked_up_refs.add(ref_val)
                for g in out.get("grievances") or []:
                    if isinstance(g, dict):
                        g_ref = normalize_tracking_ref(g.get("tracking_ref"))
                        if g_ref:
                            looked_up_refs.add(g_ref)

        forced_refs: list[str] = []
        if citizen is not None:
            for ref in explicit_turn_refs[:3]:
                if ref not in looked_up_refs and ref not in forced_refs:
                    forced_refs.append(ref)
            # Follow-up about the previously active grievance without repeating its ID.
            already_personal_lookup = any(
                s.tool_name == "personal_grievance_lookup" and s.status == "succeeded"
                for s in tool_summaries
            )
            if (
                not forced_refs
                and not explicit_turn_refs
                and session_active_ref
                and not already_personal_lookup
                and intent_id == "support.personal_grievance_status"
                and session_active_ref not in looked_up_refs
            ):
                forced_refs.append(session_active_ref)

        for ref in forced_refs:
            ref_lookup = await self._tools.execute_tool(
                "personal_grievance_lookup",
                {"lookup_mode": "by_reference", "tracking_ref": ref},
                tool_ctx,
            )
            tool_summaries.append(ref_lookup.summary)
            if ref_lookup.summary.status == "succeeded" and ref_lookup.data:
                tool_outputs.append(ref_lookup.data)

        return {
            "tool_summaries": tool_summaries,
            "citations": citations,
            "tool_outputs": tool_outputs,
            "unauthenticated_tracking_refs": unauthenticated_tracking_refs,
        }

    async def _node_compose_and_guide(self, state: SupportTurnGraphState) -> dict[str, Any]:
        session = state["session"]
        payload = state["payload"]
        locale = state["locale"]
        trace_id = state["trace_id"]
        llm_response = state["llm_response"]
        intent_id = state["intent_id"]
        tool_summaries = state.get("tool_summaries", [])
        tool_outputs = state.get("tool_outputs", [])

        compose_outputs = tool_outputs
        if _is_count_question(payload.content) and tool_outputs:
            compose_outputs = [
                {**out, "lookup_mode": "summary_counts"}
                if (
                    "grievances" in out
                    and "counts_by_status" in out
                    and out.get("lookup_mode") != "by_reference"
                )
                else out
                for out in tool_outputs
            ]

        try:
            final_reply = self._compose_reply(
                llm_response,
                tool_summaries,
                compose_outputs,
                locale,
                user_query=payload.content,
                unauthenticated_tracking_refs=state.get("unauthenticated_tracking_refs") or None,
            )
        except TypeError:
            final_reply = self._compose_reply(llm_response, tool_summaries, compose_outputs, locale)
        if state.get("quarantined_injection_notice"):
            q_notice = str(state["quarantined_injection_notice"]).strip()
            if q_notice and q_notice not in final_reply:
                final_reply = f"{q_notice}\n\n{final_reply}".strip() if final_reply else q_notice

        final_reply, leak_triggered = sanitize_assistant_reply(
            final_reply, locale=llm_response.language
        )
        if leak_triggered:
            self._telemetry.emit(
                "support.safety.triggered",
                outcome="blocked",
                trace_id=trace_id,
                safe_dimensions={"rule": "output_leak_guard"},
            )

        actions: list[SuggestedAction] = sanitize_suggested_actions(
            llm_response.suggested_topic_ids,
            locale=llm_response.language,
        )
        for output in tool_outputs:
            topic_id = output.get("topic_id")
            if isinstance(topic_id, str):
                actions.extend(sanitize_suggested_actions([topic_id], locale=llm_response.language))
        deduped_actions: list[SuggestedAction] = []
        seen_topics: set[str] = set()
        for act in actions:
            if act.topic_id not in seen_topics:
                seen_topics.add(act.topic_id)
                deduped_actions.append(act)

        active_ref: str | None = None
        for output in tool_outputs:
            g_list = output.get("grievances")
            if isinstance(g_list, list) and len(g_list) == 1 and isinstance(g_list[0], dict):
                ref = g_list[0].get("tracking_ref")
                if isinstance(ref, str):
                    active_ref = ref

        dynamic_guide_action: DynamicGuideAction | None = None
        next_guidance_state = session.conversation_state.guidance_state
        for output in tool_outputs:
            raw_act = output.get("dynamic_guide_action")
            if isinstance(raw_act, dict):
                dynamic_guide_action = DynamicGuideAction.model_validate(raw_act)
                if dynamic_guide_action.action == "stop":
                    next_guidance_state = next_guidance_state.model_copy(
                        update={"status": "CANCELLED", "highlighted_target": None}
                    )
                elif dynamic_guide_action.action == "clear_highlight":
                    next_guidance_state = next_guidance_state.model_copy(
                        update={"status": "OBSERVING", "highlighted_target": None}
                    )
                else:
                    next_guidance_state = GuidanceSessionState(
                        status="WAITING_FOR_USER"
                        if dynamic_guide_action.action == "wait_for_user"
                        else "GUIDING",
                        goal=payload.content[:300],
                        current_route=(
                            payload.page_observation.route
                            if payload.page_observation
                            else next_guidance_state.current_route
                        ),
                        page_state_revision=(
                            payload.page_observation.revision
                            if payload.page_observation
                            else next_guidance_state.page_state_revision
                        ),
                        highlighted_target=dynamic_guide_action.target_id,
                        recommended_action=dynamic_guide_action.action,
                        expected_outcome=dynamic_guide_action.expected_outcome,
                        observed_actions=next_guidance_state.observed_actions,
                        completed_milestones=[],
                    )

        consulted_nav = any(t.tool_name == "consult_navigation_agent" for t in tool_summaries)
        has_draft_signal = bool(
            llm_response.draft_stage != "none"
            or llm_response.client_action != "none"
            or llm_response.grievance_draft is not None
            or intent_id == "support.submission_guidance"
            or (
                session.conversation_state.active_task == "grievance_drafting"
                and intent_id
                not in {
                    "support.app_navigation",
                    "support.personal_grievance_status",
                    "support.human_handoff",
                    "support.callback_request",
                }
            )
        )
        allow_auto_nav = bool(
            dynamic_guide_action is None
            and payload.page_observation is not None
            and not llm_response.clarification_needed
            and (
                (consulted_nav and llm_response.draft_stage != "gathering_info")
                or (intent_id == "support.app_navigation" and not has_draft_signal)
            )
        )
        if allow_auto_nav:
            safe_nav_text = state.get("outbound_user_message") or payload.content
            recent_ctx = " ".join(m["content"] for m in state.get("outbound_context", [])[-2:])
            nav_goal = f"{safe_nav_text} ({recent_ctx})" if recent_ctx else safe_nav_text
            # Start fresh milestones unless the user explicitly asks to continue
            cont_phrases = ("next step", "continue", "what next", "after")
            is_continue = any(k in safe_nav_text.lower() for k in cont_phrases)
            seed_state = (
                next_guidance_state
                if is_continue and next_guidance_state.goal
                else GuidanceSessionState(
                    status="PLANNING",
                    goal=safe_nav_text[:300],
                    current_route=(
                        payload.page_observation.route if payload.page_observation else "/"
                    ),
                    page_state_revision=(
                        payload.page_observation.revision if payload.page_observation else 0
                    ),
                )
            )
            nav_res = await self._navigator_agent.resolve(
                goal=nav_goal,
                locale=llm_response.language,
                observation=payload.page_observation,
                page_context=payload.page_context,
                prior_guidance_state=seed_state,
            )
            if nav_res.action is not None:
                dynamic_guide_action = nav_res.action
            if nav_res.guidance_state is not None:
                # Preserve scrubbed/quarantined user message as goal for subsequent steps
                next_guidance_state = nav_res.guidance_state.model_copy(
                    update={"goal": safe_nav_text[:300]}
                )

        catalog_snapshot = state.get("catalog_snapshot") or CatalogSnapshot()
        conv_state = session.conversation_state
        next_drafts: dict[str, GrievanceDraftProgressState] = dict(conv_state.drafts)
        next_draft_order: list[str] = list(conv_state.draft_order)
        current_active_id = conv_state.active_draft_id or conv_state.draft_state.draft_id or None

        # Migrate legacy single draft_state into drafts map without losing prior fields.
        if (
            current_active_id
            and current_active_id not in next_drafts
            and (conv_state.draft_state.active or conv_state.draft_state.category_id)
        ):
            next_drafts[current_active_id] = conv_state.draft_state
            if current_active_id not in next_draft_order:
                next_draft_order.append(current_active_id)

        # Optimistic concurrency guard: reject stale responses targeting an older draft version.
        if (
            payload.target_draft_id
            and payload.expected_draft_version is not None
            and payload.target_draft_id in next_drafts
            and payload.expected_draft_version < next_drafts[payload.target_draft_id].version
        ):
            current_target = next_drafts[payload.target_draft_id]
            return {
                "final_reply": (
                    "Your draft was updated in a newer turn, so I ignored an older out-of-order "
                    "response to protect your latest changes."
                ),
                "deduped_actions": deduped_actions,
                "active_ref": active_ref,
                "dynamic_guide_action": None,
                "next_guidance_state": next_guidance_state,
                "next_active_task": conv_state.active_task,
                "next_draft_state": current_target,
                "next_active_draft_id": current_active_id,
                "next_drafts": next_drafts,
                "next_draft_order": next_draft_order,
                "resolved_intents": list(llm_response.intents),
                "coverage_report": None,
                "stale_ignored": True,
                "client_action": "none",
                "grievance_draft": None,
                "attach_uploaded_files_to_form": False,
            }

        transition = (
            payload.task_transition
            if payload.task_transition and payload.task_transition != "none"
            else llm_response.task_transition
        )
        requested_target_id = payload.target_draft_id or llm_response.target_draft_id
        prev_draft_state = conv_state.draft_state
        next_active_draft_id = current_active_id
        stale_ignored = False
        current_turn_text = payload.content or ""
        cc_ctx = payload.client_context
        claimed_locations_by_draft: dict[str, tuple[str, str]] = {}
        rejected_patch_events: list[DraftIdentityResolution] = []
        patches = list(llm_response.draft_patches[:3])
        created_fresh_draft_this_turn = False
        auto_forked_new_issue = False
        auto_fork_prev_label = ""
        applied_patch_to_active = False
        applied_patch_to_inactive = False
        suppressed_source_preview_for_new_draft = False
        current_msg_id = str(getattr(payload, "client_message_id", None) or "").strip() or (
            f"msg:{uuid.uuid4().hex[:10]}"
        )

        # Ensure explicit update_existing patches are applied BEFORE suspend/create_new
        # so the source draft always keeps its grounded updates before being suspended.
        ui_forces_non_create = bool(
            payload.task_transition in {"switch_draft", "suspend_current", "cancel_current"}
        )

        # Deterministic guard: if the active draft is ALREADY ready_to_prefill and the citizen
        # sends a clearly different civic symptom (e.g. "water is coming out of sink" after
        # "Irregular water supply"), automatically fork into a brand-new draft instead of
        # re-emitting the completed draft.
        if (
            not ui_forces_non_create
            and not patches
            and transition in {"none", "continue"}
            and _looks_like_distinct_new_issue_after_ready_draft(prev_draft_state, current_turn_text)
        ):
            auto_fork_prev_label = (
                prev_draft_state.known_facts.get("title")
                or prev_draft_state.label
                or prev_draft_state.subcategory
                or "previous draft"
            ).strip()
            transition = "new_draft"
            auto_forked_new_issue = True
            suppressed_source_preview_for_new_draft = True
        if patches and not ui_forces_non_create:
            ordered_patches = (
                [p for p in patches if p.action == "update_existing"]
                + [p for p in patches if p.action == "suspend"]
                + [p for p in patches if p.action == "create_new"]
            )
            # Ensure legacy active draft exists in next_drafts before patching.
            if (
                current_active_id
                and current_active_id not in next_drafts
                and (
                    prev_draft_state.active
                    or prev_draft_state.category_id
                    or prev_draft_state.label
                )
            ):
                next_drafts[current_active_id] = prev_draft_state
                if current_active_id not in next_draft_order:
                    next_draft_order.append(current_active_id)

            for patch in ordered_patches:
                resolution = resolve_draft_target(
                    action=patch.action,
                    drafts=next_drafts,
                    patch=patch,
                    catalog_snapshot=catalog_snapshot,
                    current_turn_text=current_turn_text,
                    current_active_id=current_active_id,
                    payload_target_draft_id=payload.target_draft_id,
                    explicit_label_hint=llm_response.new_draft_label,
                )
                if resolution.outcome in {"reject_incompatible", "reject_stale", "ambiguous"}:
                    rejected_patch_events.append(resolution)
                    continue

                if patch.action == "update_existing":
                    tgt_id = resolution.target_draft_id
                    if not tgt_id or tgt_id not in next_drafts:
                        continue
                    tgt_draft = next_drafts[tgt_id]
                    other_claims = {
                        k for d_id, k in claimed_locations_by_draft.items() if d_id != tgt_id
                    }
                    reuse_src = (
                        next_drafts.get(patch.reuse_location_from_draft_id)
                        if patch.reuse_location_from_draft_id
                        else None
                    )
                    updated_tgt, claim_key = _apply_draft_patch_to_state(
                        target_draft=tgt_draft,
                        patch=patch,
                        catalog_snapshot=catalog_snapshot,
                        current_turn_text=current_turn_text,
                        client_context=cc_ctx,
                        claimed_locations_by_other_drafts=other_claims,
                        reuse_source_draft=reuse_src,
                        is_new_draft=False,
                    )
                    next_drafts[tgt_id] = updated_tgt
                    if claim_key is not None:
                        claimed_locations_by_draft[tgt_id] = claim_key
                    if tgt_id == next_active_draft_id:
                        prev_draft_state = updated_tgt
                        applied_patch_to_active = True
                    else:
                        applied_patch_to_inactive = True
                elif patch.action == "suspend":
                    tgt_id = resolution.target_draft_id
                    if tgt_id and tgt_id in next_drafts:
                        next_drafts[tgt_id] = suspend_draft_copy(next_drafts[tgt_id])
                        if tgt_id == next_active_draft_id:
                            prev_draft_state = next_drafts[tgt_id]
                elif patch.action == "create_new":
                    if resolution.outcome == "matched_existing" and resolution.target_draft_id:
                        existing_match_id = resolution.target_draft_id
                        if (
                            current_active_id
                            and current_active_id != existing_match_id
                            and current_active_id in next_drafts
                        ):
                            next_drafts[current_active_id] = suspend_draft_copy(
                                next_drafts[current_active_id]
                            )
                        ex_target = next_drafts[existing_match_id].model_copy(
                            update={
                                "active": True,
                                "lifecycle_stage": (
                                    "gathering_info"
                                    if next_drafts[existing_match_id].lifecycle_stage
                                    == "suspended"
                                    else next_drafts[existing_match_id].lifecycle_stage
                                ),
                            }
                        )
                        other_claims = {
                            k
                            for d_id, k in claimed_locations_by_draft.items()
                            if d_id != existing_match_id
                        }
                        updated_ex, ex_claim = _apply_draft_patch_to_state(
                            target_draft=ex_target,
                            patch=patch,
                            catalog_snapshot=catalog_snapshot,
                            current_turn_text=current_turn_text,
                            client_context=cc_ctx,
                            claimed_locations_by_other_drafts=other_claims,
                            reuse_source_draft=(
                                next_drafts.get(patch.reuse_location_from_draft_id)
                                if patch.reuse_location_from_draft_id
                                else None
                            ),
                            is_new_draft=False,
                        )
                        next_drafts[existing_match_id] = updated_ex
                        if ex_claim is not None:
                            claimed_locations_by_draft[existing_match_id] = ex_claim
                        prev_draft_state = updated_ex
                        next_active_draft_id = existing_match_id
                        current_active_id = existing_match_id
                        applied_patch_to_active = True
                        if llm_response.grievance_draft is not None and not (
                            _draft_matches_grievance_preview(
                                updated_ex, llm_response.grievance_draft
                            )
                        ):
                            suppressed_source_preview_for_new_draft = True
                        continue

                    # Suspend current active draft intact (with any update_existing just applied).
                    if current_active_id and current_active_id in next_drafts:
                        next_drafts[current_active_id] = suspend_draft_copy(
                            next_drafts[current_active_id]
                        )
                    elif prev_draft_state.active or prev_draft_state.category_id:
                        old_id = prev_draft_state.draft_id or new_draft_id()
                        next_drafts[old_id] = suspend_draft_copy(
                            prev_draft_state.model_copy(update={"draft_id": old_id})
                        )
                        if old_id not in next_draft_order:
                            next_draft_order.append(old_id)
                    fresh_id = new_draft_id()
                    fresh_seed = GrievanceDraftProgressState(
                        draft_id=fresh_id,
                        version=1,
                        label=(patch.label or llm_response.new_draft_label or "")[:120],
                        active=True,
                        stage="gathering_info",
                        lifecycle_stage="gathering_info",
                    )
                    other_claims = set(claimed_locations_by_draft.values())
                    reuse_id = (
                        patch.reuse_location_from_draft_id
                        or llm_response.reuse_location_from_draft_id
                    )
                    reuse_src = next_drafts.get(reuse_id) if reuse_id else None
                    new_draft_state, claim_key = _apply_draft_patch_to_state(
                        target_draft=fresh_seed,
                        patch=patch,
                        catalog_snapshot=catalog_snapshot,
                        current_turn_text=current_turn_text,
                        client_context=cc_ctx,
                        claimed_locations_by_other_drafts=other_claims,
                        reuse_source_draft=reuse_src,
                        is_new_draft=True,
                    )
                    next_drafts[fresh_id] = new_draft_state
                    next_draft_order.append(fresh_id)
                    if claim_key is not None:
                        claimed_locations_by_draft[fresh_id] = claim_key
                    prev_draft_state = new_draft_state
                    next_active_draft_id = fresh_id
                    current_active_id = fresh_id
                    created_fresh_draft_this_turn = True
                    applied_patch_to_active = True
                    # Do not let a flat grievance_draft meant for the source draft pre-fill
                    # the freshly created draft.
                    if llm_response.grievance_draft is not None and not (
                        _draft_matches_grievance_preview(
                            new_draft_state, llm_response.grievance_draft
                        )
                    ):
                        suppressed_source_preview_for_new_draft = True

        elif transition == "new_draft":
            # Shared identity resolver path when model omitted draft_patches.
            source_id = current_active_id
            source_draft_obj: GrievanceDraftProgressState | None = (
                next_drafts.get(source_id) if source_id else None
            )
            if source_draft_obj is None and (
                prev_draft_state.active
                or prev_draft_state.category_id
                or prev_draft_state.label
            ):
                source_id = prev_draft_state.draft_id or new_draft_id()
                source_draft_obj = prev_draft_state.model_copy(update={"draft_id": source_id})
                next_drafts[source_id] = source_draft_obj
                if source_id not in next_draft_order:
                    next_draft_order.append(source_id)

            flat_draft = llm_response.grievance_draft
            flat_targets_source = _flat_payload_targets_source_draft(
                source_draft_obj, flat_draft, llm_response.new_draft_label
            )
            if flat_targets_source and flat_draft is not None:
                src_patch = DraftFieldPatch(
                    action="update_existing",
                    category_id=flat_draft.category_id or None,
                    category_name=flat_draft.category_name or None,
                    subcategory=flat_draft.subcategory or None,
                    department_name=flat_draft.department_name or None,
                    taluka_name=flat_draft.taluka_name or None,
                    jurisdiction_id=flat_draft.jurisdiction_id or None,
                    locality=flat_draft.locality or None,
                    incident_date=flat_draft.incident_date,
                    incident_duration=flat_draft.incident_duration,
                    reference_number=flat_draft.reference_number or None,
                    desired_outcome=flat_draft.desired_outcome or None,
                    known_facts=dict(llm_response.known_facts),
                )
                src_res = resolve_draft_target(
                    action="update_existing",
                    drafts=next_drafts,
                    patch=src_patch,
                    catalog_snapshot=catalog_snapshot,
                    current_turn_text=current_turn_text,
                    current_active_id=source_id,
                    payload_target_draft_id=payload.target_draft_id,
                )
                if src_res.outcome == "matched_existing" and src_res.target_draft_id:
                    resolved_src_id = src_res.target_draft_id
                    updated_src, src_claim = _apply_draft_patch_to_state(
                        target_draft=next_drafts[resolved_src_id],
                        patch=src_patch,
                        catalog_snapshot=catalog_snapshot,
                        current_turn_text=current_turn_text,
                        client_context=cc_ctx,
                        claimed_locations_by_other_drafts=set(),
                        reuse_source_draft=None,
                        is_new_draft=False,
                    )
                    next_drafts[resolved_src_id] = suspend_draft_copy(updated_src)
                    if src_claim is not None:
                        claimed_locations_by_draft[resolved_src_id] = src_claim
                    suppressed_source_preview_for_new_draft = True
                elif src_res.outcome in {"reject_incompatible", "reject_stale", "ambiguous"}:
                    rejected_patch_events.append(src_res)
                    suppressed_source_preview_for_new_draft = True
                if source_id and source_id in next_drafts:
                    next_drafts[source_id] = suspend_draft_copy(next_drafts[source_id])
            elif source_draft_obj is not None and source_id:
                next_drafts[source_id] = suspend_draft_copy(source_draft_obj)

            # Reuse an existing open matching draft via the SAME shared identity resolver
            # instead of unconditionally spawning a duplicate draft ID.
            new_patch_seed = DraftFieldPatch(
                action="create_new",
                label=(llm_response.new_draft_label or "")[:120] or None,
                category_id=(
                    flat_draft.category_id
                    if (flat_draft is not None and not flat_targets_source and flat_draft.category_id)
                    else None
                ),
                category_name=(
                    flat_draft.category_name
                    if (flat_draft is not None and not flat_targets_source and flat_draft.category_name)
                    else None
                ),
                subcategory=(
                    flat_draft.subcategory
                    if (flat_draft is not None and not flat_targets_source and flat_draft.subcategory)
                    else None
                ),
                department_name=(
                    flat_draft.department_name
                    if (flat_draft is not None and not flat_targets_source and flat_draft.department_name)
                    else None
                ),
                taluka_name=(
                    flat_draft.taluka_name
                    if (flat_draft is not None and not flat_targets_source and flat_draft.taluka_name)
                    else None
                ),
                locality=(
                    flat_draft.locality
                    if (flat_draft is not None and not flat_targets_source and flat_draft.locality)
                    else None
                ),
                reuse_location_from_draft_id=llm_response.reuse_location_from_draft_id,
            )
            new_res = resolve_draft_target(
                action="create_new",
                drafts=next_drafts,
                patch=new_patch_seed,
                catalog_snapshot=catalog_snapshot,
                current_turn_text=current_turn_text,
                current_active_id=source_id,
                payload_target_draft_id=payload.target_draft_id,
                explicit_label_hint=llm_response.new_draft_label,
            )
            if new_res.outcome == "ambiguous":
                rejected_patch_events.append(new_res)
                if source_id and source_id in next_drafts:
                    prev_draft_state = next_drafts[source_id]
                    next_active_draft_id = source_id
            elif new_res.outcome == "matched_existing" and new_res.target_draft_id:
                existing_id = new_res.target_draft_id
                reused_base = next_drafts[existing_id].model_copy(
                    update={
                        "active": True,
                        "lifecycle_stage": (
                            "gathering_info"
                            if next_drafts[existing_id].lifecycle_stage == "suspended"
                            else next_drafts[existing_id].lifecycle_stage
                        ),
                    }
                )
                other_claims = {
                    k for d_id, k in claimed_locations_by_draft.items() if d_id != existing_id
                }
                updated_reused, reused_claim = _apply_draft_patch_to_state(
                    target_draft=reused_base,
                    patch=new_patch_seed,
                    catalog_snapshot=catalog_snapshot,
                    current_turn_text=current_turn_text,
                    client_context=cc_ctx,
                    claimed_locations_by_other_drafts=other_claims,
                    reuse_source_draft=(
                        next_drafts.get(llm_response.reuse_location_from_draft_id)
                        if llm_response.reuse_location_from_draft_id
                        else None
                    ),
                    is_new_draft=False,
                )
                next_drafts[existing_id] = updated_reused
                if reused_claim is not None:
                    claimed_locations_by_draft[existing_id] = reused_claim
                prev_draft_state = updated_reused
                next_active_draft_id = existing_id
                applied_patch_to_active = True
            else:
                fresh_id = new_draft_id()
                prev_draft_state = GrievanceDraftProgressState(
                    draft_id=fresh_id,
                    version=1,
                    label=(
                        current_turn_text.strip()[:80]
                        if auto_forked_new_issue
                        else (llm_response.new_draft_label or "")[:120]
                    ),
                    active=True,
                    stage="gathering_info",
                    lifecycle_stage="gathering_info",
                    source_message_ids=[current_msg_id],
                    known_facts=(
                        {"title": current_turn_text.strip()[:160]}
                        if auto_forked_new_issue and current_turn_text.strip()
                        else {}
                    ),
                )
                # Explicit cross-draft location reuse ONLY when citizen explicitly requested it.
                reuse_id = llm_response.reuse_location_from_draft_id
                if (
                    reuse_id
                    and reuse_id in next_drafts
                    and _explicit_location_reuse_in_text(current_turn_text)
                ):
                    src_d = next_drafts[reuse_id]
                    if (
                        src_d.location_confirmed
                        and src_d.location_source in _VERIFIED_LOCATION_SOURCES
                        and (src_d.locality or src_d.taluka_name)
                    ):
                        prev_draft_state = prev_draft_state.model_copy(
                            update={
                                "district_name": src_d.district_name,
                                "jurisdiction_id": src_d.jurisdiction_id,
                                "taluka_name": src_d.taluka_name,
                                "locality": src_d.locality,
                                "latitude": src_d.latitude,
                                "longitude": src_d.longitude,
                                "accuracy_metres": src_d.accuracy_metres,
                                "location_captured_at": src_d.location_captured_at,
                                "location_source": "user_confirmed_suggestion",
                                "location_confirmed": True,
                            }
                        )
                prev_draft_state = prev_draft_state.model_copy(
                    update={"missing_fields": recompute_draft_missing_fields(prev_draft_state)}
                )
                next_active_draft_id = fresh_id
                next_drafts[fresh_id] = prev_draft_state
                next_draft_order.append(fresh_id)
                created_fresh_draft_this_turn = True
        elif transition == "switch_draft" and requested_target_id in next_drafts:
            if (
                current_active_id
                and current_active_id != requested_target_id
                and current_active_id in next_drafts
            ):
                next_drafts[current_active_id] = suspend_draft_copy(next_drafts[current_active_id])
            prev_draft_state = next_drafts[requested_target_id].model_copy(
                update={
                    "active": True,
                    "lifecycle_stage": (
                        "gathering_info"
                        if next_drafts[requested_target_id].lifecycle_stage == "suspended"
                        else next_drafts[requested_target_id].lifecycle_stage
                    ),
                }
            )
            next_active_draft_id = requested_target_id
        elif transition == "suspend_current" and current_active_id in next_drafts:
            suspended = suspend_draft_copy(next_drafts[current_active_id])
            next_drafts[current_active_id] = suspended
            prev_draft_state = suspended
        elif transition == "cancel_current" and current_active_id in next_drafts:
            cancelled = next_drafts[current_active_id].model_copy(
                update={
                    "active": False,
                    "stage": "idle",
                    "lifecycle_stage": "cancelled",
                    "version": next_drafts[current_active_id].version + 1,
                }
            )
            next_drafts[current_active_id] = cancelled
            prev_draft_state = GrievanceDraftProgressState()
            next_active_draft_id = None
        elif has_draft_signal and not next_active_draft_id:
            fresh_id = new_draft_id()
            prev_draft_state = prev_draft_state.model_copy(
                update={
                    "draft_id": fresh_id,
                    "label": prev_draft_state.label or (llm_response.new_draft_label or "")[:120],
                }
            )
            next_active_draft_id = fresh_id

        merged_msg_ids = list(
            dict.fromkeys([*prev_draft_state.source_message_ids, current_msg_id])
        )[-40:]
        if auto_forked_new_issue:
            merged_msg_ids = [current_msg_id]
        merged_facts = dict(prev_draft_state.known_facts)
        # Never dump flat source-draft known_facts into a freshly created draft or when
        # explicit per-draft patches carry each draft's own grounded known_facts.
        if (
            not suppressed_source_preview_for_new_draft
            and not auto_forked_new_issue
            and not patches
        ):
            for k, v in llm_response.known_facts.items():
                clean_k = str(k).strip()[:64]
                clean_v = str(v).strip()[:300]
                if clean_k and clean_v:
                    # Defer location keys until after verify_per_draft_location_evidence runs.
                    if clean_k.lower() in _LOC_FACT_KEYS:
                        continue
                    merged_facts[clean_k] = clean_v
            if len(merged_facts) > 20:
                merged_facts = dict(list(merged_facts.items())[-20:])

        patched_inactive_only = bool(
            patches
            and applied_patch_to_inactive
            and not applied_patch_to_active
            and not created_fresh_draft_this_turn
        )
        # Never let a flat grievance_draft from another draft contaminate the active draft
        # whenever explicit draft_patches were emitted in this turn.
        if patches and llm_response.grievance_draft is not None:
            if patched_inactive_only or not _draft_matches_grievance_preview(
                prev_draft_state, llm_response.grievance_draft
            ):
                suppressed_source_preview_for_new_draft = True

        client_action = llm_response.client_action
        grievance_draft = (
            None if suppressed_source_preview_for_new_draft else llm_response.grievance_draft
        )
        if suppressed_source_preview_for_new_draft:
            if client_action in {"prefill_grievance_form", "prompt_evidence_upload"}:
                client_action = "none"
        gps_explicitly_unavailable = bool(
            payload.client_context is not None and payload.client_context.gps_available is False
        )
        location_perm_requested = (not gps_explicitly_unavailable) and any(
            out.get("location_status") == "awaiting_user_permission" for out in tool_outputs
        )
        location_perm_denied = any(
            out.get("location_status") == "denied" for out in tool_outputs
        ) or (
            gps_explicitly_unavailable
            and (
                client_action == "request_live_location"
                or any(out.get("location_status") == "awaiting_user_permission" for out in tool_outputs)
            )
        )
        if gps_explicitly_unavailable and client_action == "request_live_location":
            # Never re-trigger browser permission prompts after the user declined/dismissed GPS.
            client_action = "none"
        if location_perm_requested:
            # Wait cleanly for user's browser Accept/Reject prompt before producing draft
            client_action = "request_live_location"
            grievance_draft = None
        elif llm_response.draft_stage == "gathering_info" or (
            has_draft_signal and llm_response.clarification_needed
        ):
            # Never emit premature form-fill draft mid-Q&A
            grievance_draft = None
        elif llm_response.draft_stage == "ready_to_prefill":
            if grievance_draft is None:
                # Never fabricate a draft by dumping raw chat text when the LLM omitted one.
                client_action = "none"
            else:
                grievance_draft = grievance_draft.model_copy(update={"ready_to_prefill": True})
                if client_action == "none":
                    client_action = "prefill_grievance_form"

        cc_ctx = payload.client_context
        # When explicit draft_patches were emitted, NEVER let flat grievance_draft fields
        # overwrite the active draft's already-verified per-draft location!
        meta_loc_source = (
            None
            if (suppressed_source_preview_for_new_draft or bool(patches))
            else (grievance_draft or llm_response.grievance_draft)
        )
        other_turn_claims = {
            k for d_id, k in claimed_locations_by_draft.items() if d_id != next_active_draft_id
        }
        cand_tal_check = (meta_loc_source.taluka_name or "").strip() if meta_loc_source else ""
        cand_loc_check = (meta_loc_source.locality or "").strip() if meta_loc_source else ""
        cand_jur_check = (meta_loc_source.jurisdiction_id or "").strip() if meta_loc_source else ""
        if bool(patches) and meta_loc_source is None:
            cand_tal_check = prev_draft_state.taluka_name
            cand_loc_check = prev_draft_state.locality
            cand_jur_check = prev_draft_state.jurisdiction_id
        # Fall back to LLM known_facts only when no explicit draft_patches were emitted
        # (prevents flat source-draft known_facts from leaking across drafts).
        if not patches:
            if not cand_tal_check:
                cand_tal_check = str(
                    llm_response.known_facts.get("taluka_name")
                    or llm_response.known_facts.get("taluka")
                    or ""
                ).strip()
            if not cand_loc_check:
                cand_loc_check = str(llm_response.known_facts.get("locality") or "").strip()
            if not cand_jur_check:
                cand_jur_check = str(llm_response.known_facts.get("jurisdiction_id") or "").strip()

        (
            resolved_location_confirmed,
            resolved_location_source,
            verified_tal_val,
            verified_loc_val,
            verified_jur_val,
        ) = verify_per_draft_location_evidence(
            target_draft=prev_draft_state,
            candidate_taluka=cand_tal_check,
            candidate_locality=cand_loc_check,
            candidate_jurisdiction_id=cand_jur_check,
            location_evidence_text=None,
            current_turn_text=current_turn_text,
            client_context=cc_ctx,
            claimed_locations_by_other_drafts=other_turn_claims,
        )
        suggested_loc_clean = (cc_ctx.saved_locality or "").strip().lower() if cc_ctx else ""
        suggested_tal_clean = (cc_ctx.saved_taluka_name or "").strip().lower() if cc_ctx else ""
        blocked_for_unconfirmed_location = False
        blocked_for_coherence = False
        coherence_verdict_out: DraftCoherenceVerdict | None = None

        if grievance_draft is not None:
            prior_updates: dict[str, Any] = {}
            if not grievance_draft.incident_date and prev_draft_state.incident_date:
                prior_updates["incident_date"] = prev_draft_state.incident_date
            if not grievance_draft.incident_duration and prev_draft_state.incident_duration:
                prior_updates["incident_duration"] = prev_draft_state.incident_duration
            if not grievance_draft.reference_number and prev_draft_state.reference_number:
                prior_updates["reference_number"] = prev_draft_state.reference_number
            if not grievance_draft.desired_outcome and prev_draft_state.desired_outcome:
                prior_updates["desired_outcome"] = prev_draft_state.desired_outcome
            prior_updates["jurisdiction_id"] = verified_jur_val
            prior_updates["taluka_name"] = verified_tal_val
            prior_updates["locality"] = verified_loc_val
            prior_updates["location_source"] = resolved_location_source
            prior_updates["location_confirmed"] = resolved_location_confirmed
            if prior_updates:
                grievance_draft = grievance_draft.model_copy(update=prior_updates)

            # Enrich ONLY timing/reference/catalog metadata from the LLM's own draft + current
            # turn phrasing — NEVER dump the full raw chat history into title/description.
            derived_date, derived_duration = _extract_relative_timing(payload.content)
            if not grievance_draft.incident_date:
                date_match = _ISO_DATE_RE.search(payload.content)
                candidate_date = date_match.group(1) if date_match else derived_date
                if candidate_date:
                    parsed_date = sanitize_incident_date_value(candidate_date)
                    if parsed_date:
                        grievance_draft = grievance_draft.model_copy(
                            update={"incident_date": parsed_date}
                        )
            if derived_duration and (
                not grievance_draft.incident_duration
                or (
                    grievance_draft.incident_duration == "today_new"
                    and derived_duration != "today_new"
                )
            ):
                grievance_draft = grievance_draft.model_copy(
                    update={"incident_duration": derived_duration}
                )
            if not grievance_draft.reference_number:
                ref_match = _REF_CODE_RE.search(payload.content)
                if ref_match:
                    candidate_ref = sanitize_reference_number_value(ref_match.group(1))
                    if candidate_ref and any(ch.isdigit() for ch in candidate_ref):
                        grievance_draft = grievance_draft.model_copy(
                            update={"reference_number": candidate_ref}
                        )
            grievance_draft = ground_grievance_draft(grievance_draft, catalog_snapshot)

            # Declarative backend completeness gate: never allow ready_to_prefill without a
            # location confirmed for THIS incident (never silently reuse unconfirmed suggestions).
            has_confirmed_taluka_now = bool((verified_tal_val or verified_jur_val).strip())
            if (
                not resolved_location_confirmed
                or (resolved_location_confirmed and verified_loc_val and not has_confirmed_taluka_now)
            ) and (
                grievance_draft.ready_to_prefill
                or llm_response.draft_stage == "ready_to_prefill"
                or client_action in {"prompt_evidence_upload", "prefill_grievance_form"}
            ):
                blocked_for_unconfirmed_location = not resolved_location_confirmed
                blocked_for_missing_taluka = bool(
                    resolved_location_confirmed and not has_confirmed_taluka_now
                )
                grievance_draft = None
                client_action = "none"
                has_false_claim = bool(_FALSE_PREFILL_CLAIM_RE.search(final_reply))
                if blocked_for_missing_taluka:
                    tal_hint = (
                        (cc_ctx.saved_taluka_name or "").strip() if cc_ctx else ""
                    )
                    tal_prompt = (
                        f"I have noted {verified_loc_val}. Before I pre-fill your form, "
                        f"please confirm the exact Taluka in Nanded district"
                        + (f" (should I use {tal_hint}?)" if tal_hint else "")
                        + " or tap Use live location."
                    )
                    if has_false_claim or "?" not in final_reply:
                        final_reply = tal_prompt
                elif (
                    has_false_claim
                    or "?" not in final_reply
                    or (
                        "exact location" not in final_reply.lower()
                        and "taluka" not in final_reply.lower()
                    )
                ):
                    if suggested_loc_clean or suggested_tal_clean:
                        suggestion_label = ", ".join(
                            p
                            for p in (
                                (cc_ctx.saved_locality or "").strip() if cc_ctx else "",
                                (cc_ctx.saved_taluka_name or "").strip() if cc_ctx else "",
                            )
                            if p
                        )
                        prompt_text = (
                            f"Before I pre-fill the form, please confirm the exact location "
                            f"(village/ward, landmark, and Taluka) for this issue — should I use "
                            f"your saved suggestion ({suggestion_label}), a different location, or "
                            "check your live GPS location?"
                        )
                    else:
                        prompt_text = (
                            "Before I pre-fill the form, could you share the exact location "
                            "(village/ward, landmark, and Taluka) where this issue is happening "
                            "— or let me know if you want to share your live GPS location?"
                        )
                    final_reply = (
                        prompt_text
                        if has_false_claim
                        else f"{final_reply.rstrip()} {prompt_text}"
                    )
            elif client_action in {"prompt_evidence_upload", "prefill_grievance_form"}:
                grievance_draft = grievance_draft.model_copy(update={"ready_to_prefill": True})
            if (
                grievance_draft is not None
                and not grievance_draft.locality
                and location_perm_denied
            ):
                if "fill it manually" not in final_reply.lower():
                    final_reply = (
                        f"{final_reply.rstrip()} You denied browser location access, so I kept the "
                        "Locality / Area field blank for you to fill manually."
                    )

        # Whole-draft real-world plausibility & coherence gate before exposing pre-fill.
        if (
            grievance_draft is not None
            and grievance_draft.ready_to_prefill
            and client_action in {"prompt_evidence_upload", "prefill_grievance_form"}
        ):
            if llm_response.coherence_verdict not in {"not_applicable", "valid"}:
                coherence_verdict_out = DraftCoherenceVerdict(
                    is_coherent=False,
                    verdict=llm_response.coherence_verdict,
                    issues=list(llm_response.coherence_issues[:6]),
                    follow_up_question=llm_response.reply[:500] if llm_response.reply else None,
                    problematic_fields=(
                        ["locality", "taluka", "location_confirmation"]
                        if llm_response.coherence_verdict == "implausible_location"
                        else ["description", "title"]
                    ),
                )
            else:
                eval_categories = [
                    {
                        "category_id": c.category_id,
                        "category_name": c.category_name,
                        "subcategory": c.subcategory,
                        "department_name": c.department_name,
                    }
                    for c in catalog_snapshot.categories
                ]
                redact_flag = bool(state.get("redact_cloud"))
                eval_draft = (
                    grievance_draft.model_copy(
                        update={
                            "title": scrub_personal_data_for_cloud(grievance_draft.title),
                            "description": scrub_personal_data_for_cloud(
                                grievance_draft.description
                            ),
                            "locality": scrub_personal_data_for_cloud(grievance_draft.locality),
                            "reference_number": scrub_personal_data_for_cloud(
                                grievance_draft.reference_number
                            ),
                        }
                    )
                    if redact_flag
                    else grievance_draft
                )
                # Scope coherence evidence strictly to THIS draft's own facts and the
                # current turn message — never pass unrelated turns from other drafts.
                scoped_draft_notes: list[str] = []
                for fk, fv in merged_facts.items():
                    if fk.startswith("_"):
                        continue
                    safe_fv = scrub_personal_data_for_cloud(fv) if redact_flag else fv
                    if safe_fv:
                        scoped_draft_notes.append(f"{fk}: {safe_fv}")
                scoped_citizen_messages = [
                    *scoped_draft_notes[:6],
                    state.get("outbound_user_message") or payload.content or "",
                ]
                coherence_verdict_out = await verify_draft_coherence(
                    self._provider,
                    draft=eval_draft,
                    citizen_messages=scoped_citizen_messages,
                    locale=llm_response.language,
                    trace_id=trace_id,
                    catalog_categories=eval_categories or None,
                )
            _CATEGORY_ONLY_FIELDS = {
                "category_id",
                "category_name",
                "subcategory",
                "department_name",
            }
            rec_id = (
                (coherence_verdict_out.recommended_category_id or "").strip().lower()
                if coherence_verdict_out is not None
                else ""
            )
            rec_cat = (
                next(
                    (c for c in catalog_snapshot.categories if c.category_id.lower() == rec_id),
                    None,
                )
                if rec_id and catalog_snapshot.categories
                else None
            )
            is_category_only_mismatch = bool(
                coherence_verdict_out is not None
                and not coherence_verdict_out.is_coherent
                and coherence_verdict_out.verdict == "inconsistent"
                and rec_cat is not None
                and coherence_verdict_out.problematic_fields
                and set(coherence_verdict_out.problematic_fields).issubset(_CATEGORY_ONLY_FIELDS)
            )
            if is_category_only_mismatch and rec_cat is not None:
                # Auto-reground when the ONLY issue is a misclassified category and the
                # LLM evaluator selected a verified replacement from the live catalog.
                grievance_draft = grievance_draft.model_copy(
                    update={
                        "category_id": rec_cat.category_id,
                        "category_name": rec_cat.category_name,
                        "subcategory": rec_cat.subcategory,
                        "department_name": rec_cat.department_name,
                        "category_hint": rec_cat.category_name,
                    }
                )
                self._telemetry.emit(
                    "support.draft.category_evaluated",
                    outcome="success",
                    trace_id=trace_id,
                    safe_dimensions={
                        "category_id": rec_cat.category_id,
                        "auto_corrected": True,
                        "locale": llm_response.language,
                    },
                )
            elif coherence_verdict_out is not None and not coherence_verdict_out.is_coherent:
                blocked_for_coherence = True
                if coherence_verdict_out.verdict == "implausible_location":
                    resolved_location_confirmed = False
                    resolved_location_source = "unset"
                grievance_draft = None
                client_action = "none"
                final_reply = (
                    coherence_verdict_out.follow_up_question
                    or default_coherence_fallback_question(
                        coherence_verdict_out.verdict,
                        coherence_verdict_out.issues,
                        llm_response.language,
                    )
                )
                self._telemetry.emit(
                    "support.draft.coherence_blocked",
                    outcome="unresolved",
                    trace_id=trace_id,
                    safe_dimensions={
                        "verdict": coherence_verdict_out.verdict,
                        "locale": llm_response.language,
                        "issue_count": len(coherence_verdict_out.issues),
                    },
                )
            elif (
                coherence_verdict_out is not None
                and coherence_verdict_out.is_coherent
                and rec_cat is not None
                and rec_cat.category_id.lower() != grievance_draft.category_id.strip().lower()
            ):
                grievance_draft = grievance_draft.model_copy(
                    update={
                        "category_id": rec_cat.category_id,
                        "category_name": rec_cat.category_name,
                        "subcategory": rec_cat.subcategory,
                        "department_name": rec_cat.department_name,
                        "category_hint": rec_cat.category_name,
                    }
                )
                self._telemetry.emit(
                    "support.draft.category_evaluated",
                    outcome="success",
                    trace_id=trace_id,
                    safe_dimensions={
                        "category_id": rec_cat.category_id,
                        "auto_corrected": False,
                        "locale": llm_response.language,
                    },
                )

        # B01: Model-first evidence policy with mixed-complaint physical-hazard safety check.
        computed_evidence_policy: EvidencePolicy = assess_evidence_policy(
            category_name=grievance_draft.category_name if grievance_draft else "",
            subcategory=grievance_draft.subcategory if grievance_draft else "",
            title=grievance_draft.title if grievance_draft else "",
            description=(
                grievance_draft.description if grievance_draft else (payload.content or "")
            ),
            model_hint=llm_response.evidence_policy_hint,
        )
        has_any_staged_evidence = bool(
            (payload.client_context and payload.client_context.has_staged_evidence)
            or any(a.attachable_to_form for a in state.get("merged_attachments", []))
        )
        if (
            client_action == "prompt_evidence_upload"
            and grievance_draft is not None
            and (has_any_staged_evidence or computed_evidence_policy == "optional_not_typical")
        ):
            client_action = "prefill_grievance_form"
        elif (
            client_action == "prompt_evidence_upload"
            and grievance_draft is not None
            and grievance_draft.ready_to_prefill
        ):
            # Ensure reply never contradicts the visible optional-evidence prompt (B01)
            final_reply = build_draft_evidence_prompt(grievance_draft, locale)

        if has_draft_signal:
            # Clear active spotlight highlight during Q&A drafting unless navigation was requested
            if (
                blocked_for_unconfirmed_location
                or blocked_for_coherence
                or llm_response.draft_stage == "gathering_info"
                or not consulted_nav
            ):
                dynamic_guide_action = None
            if next_guidance_state.status in {"GUIDING", "WAITING_FOR_USER", "PAUSED"}:
                next_guidance_state = next_guidance_state.model_copy(
                    update={"status": "IDLE", "highlighted_target": None}
                )
            has_verified_taluka = bool(
                (verified_tal_val or verified_jur_val).strip()
            )
            next_stage: Literal["idle", "gathering_info", "ready_to_prefill"] = (
                "gathering_info"
                if (
                    blocked_for_unconfirmed_location
                    or blocked_for_coherence
                    or (resolved_location_confirmed and not has_verified_taluka)
                )
                else (
                    "ready_to_prefill"
                    if (grievance_draft is not None and grievance_draft.ready_to_prefill)
                    or (
                        llm_response.draft_stage == "ready_to_prefill"
                        and resolved_location_confirmed
                        and has_verified_taluka
                    )
                    else "gathering_info"
                )
            )
            lifecycle_stage: DraftLifecycleStage = (
                "awaiting_location_confirmation"
                if (
                    blocked_for_unconfirmed_location
                    or (
                        blocked_for_coherence
                        and coherence_verdict_out is not None
                        and coherence_verdict_out.verdict == "implausible_location"
                    )
                )
                else (
                    "optional_evidence_decision"
                    if client_action == "prompt_evidence_upload" and grievance_draft is not None
                    else (
                        "ready_to_review" if next_stage == "ready_to_prefill" else "gathering_info"
                    )
                )
            )
            still_collecting = (
                next_stage == "gathering_info" or client_action == "prompt_evidence_upload"
            )
            cc = payload.client_context
            safe_confirmed_gps_addr = (
                (cc.gps_address or "").strip()
                if cc is not None
                and cc.gps_available is True
                and not _explicit_gps_refusal_in_text(current_turn_text)
                else ""
            )
            clear_implausible_loc = bool(
                blocked_for_coherence
                and coherence_verdict_out is not None
                and coherence_verdict_out.verdict == "implausible_location"
            )
            # Bind newly uploaded turn attachments strictly to the active draft ID.
            turn_att_ids = [
                att.attachment_id
                for att in state.get("turn_attachments", [])
                if att.attachable_to_form
            ]
            draft_att_ids = list(prev_draft_state.attachment_ids)
            for aid in turn_att_ids:
                if aid not in draft_att_ids:
                    draft_att_ids.append(aid)
            if next_active_draft_id and turn_att_ids:
                updated_merged: list[SessionAttachmentSummary] = []
                for att in state.get("merged_attachments", []):
                    if att.attachment_id in turn_att_ids and not att.draft_id:
                        updated_merged.append(
                            att.model_copy(update={"draft_id": next_active_draft_id})
                        )
                    else:
                        updated_merged.append(att)
                state["merged_attachments"] = updated_merged

            cc_gps = payload.client_context
            use_live_gps_coords = bool(
                resolved_location_source == "live_gps_confirmed"
                and cc_gps is not None
                and cc_gps.gps_available is True
            )
            gps_lat = cc_gps.gps_latitude if use_live_gps_coords else prev_draft_state.latitude
            gps_lng = cc_gps.gps_longitude if use_live_gps_coords else prev_draft_state.longitude
            gps_acc = (
                cc_gps.gps_accuracy_metres
                if use_live_gps_coords
                else prev_draft_state.accuracy_metres
            )
            gps_ts = (
                cc_gps.gps_captured_at
                if use_live_gps_coords
                else prev_draft_state.location_captured_at
            )
            ev_status = (
                "attached"
                if draft_att_ids
                else (
                    "optional_offered"
                    if client_action == "prompt_evidence_upload"
                    else prev_draft_state.evidence_status
                )
            )
            meta_draft = (
                None
                if (suppressed_source_preview_for_new_draft or bool(patches))
                else (grievance_draft or llm_response.grievance_draft)
            )
            # Never trust model self-asserted location_confirmed — rely exclusively on
            # verify_per_draft_location_evidence output.
            clear_loc = clear_implausible_loc or blocked_for_unconfirmed_location
            if clear_loc:
                resolved_location_confirmed = False
                resolved_location_source = "unset"
            next_draft_id_val = next_active_draft_id or prev_draft_state.draft_id or new_draft_id()
            next_active_draft_id = next_draft_id_val
            next_label_val = (
                ((llm_response.new_draft_label or "").strip()[:120] or prev_draft_state.label)
                if created_fresh_draft_this_turn
                else (prev_draft_state.label or derive_draft_label(prev_draft_state))
            )
            next_cat_id = (
                meta_draft.category_id
                if (
                    meta_draft is not None
                    and not applied_patch_to_active
                    and meta_draft.category_id
                )
                else prev_draft_state.category_id
            )
            next_cat_name = (
                meta_draft.category_name
                if (
                    meta_draft is not None
                    and not applied_patch_to_active
                    and meta_draft.category_name
                )
                else prev_draft_state.category_name
            )
            next_subcat = (
                meta_draft.subcategory
                if (
                    meta_draft is not None
                    and not applied_patch_to_active
                    and meta_draft.subcategory
                )
                else prev_draft_state.subcategory
            )
            next_dept_name = (
                meta_draft.department_name
                if (
                    meta_draft is not None
                    and not applied_patch_to_active
                    and meta_draft.department_name
                )
                else prev_draft_state.department_name
            )
            if grievance_draft is not None:
                # Re-ground final active preview metadata cleanly when available.
                next_cat_id = grievance_draft.category_id or next_cat_id
                next_cat_name = grievance_draft.category_name or next_cat_name
                next_subcat = grievance_draft.subcategory or next_subcat
                next_dept_name = grievance_draft.department_name or next_dept_name
                gd_title = (grievance_draft.title or "").strip()
                gd_desc = (grievance_draft.description or "").strip()
                generic_labels = {
                    "",
                    "new grievance draft",
                    "untitled grievance",
                    "grievance draft",
                    "civic grievance draft",
                    "new grievance",
                    "civic grievance",
                    "grievance",
                }
                if gd_title and gd_title.lower() not in generic_labels:
                    merged_facts["title"] = gd_title[:200]
                    if next_label_val.strip().lower() in generic_labels:
                        next_label_val = gd_title[:120]
                if gd_desc and not re.search(
                    r"has been (?:fully )?prepared and is ready (?:for you )?to (?:review and )?submit",
                    gd_desc,
                    re.IGNORECASE,
                ):
                    merged_facts["description"] = gd_desc[:2000]

            if not patches and not suppressed_source_preview_for_new_draft and not auto_forked_new_issue:
                flat_fact_keys = {str(k).strip().lower() for k in llm_response.known_facts}
                if "locality" in flat_fact_keys:
                    if verified_loc_val and not clear_loc:
                        merged_facts["locality"] = verified_loc_val[:300]
                    else:
                        merged_facts.pop("locality", None)
                if "taluka_name" in flat_fact_keys or "taluka" in flat_fact_keys:
                    if verified_tal_val and not clear_loc:
                        merged_facts["taluka_name"] = verified_tal_val[:300]
                    else:
                        merged_facts.pop("taluka_name", None)
                if "jurisdiction_id" in flat_fact_keys:
                    if verified_jur_val and not clear_loc:
                        merged_facts["jurisdiction_id"] = verified_jur_val[:300]
                    else:
                        merged_facts.pop("jurisdiction_id", None)
            elif clear_loc:
                for lk in _LOC_FACT_KEYS:
                    merged_facts.pop(lk, None)
            if patched_inactive_only:
                # Active draft was NOT targeted by any patch in this turn — preserve it verbatim.
                next_draft_state = prev_draft_state
                next_active_task = (
                    "grievance_drafting" if prev_draft_state.active else "none"
                )
            else:
                next_version = (
                    prev_draft_state.version
                    if (
                        created_fresh_draft_this_turn
                        and prev_draft_state.version == 1
                        and not applied_patch_to_active
                    )
                    else (
                        prev_draft_state.version
                        if applied_patch_to_active and grievance_draft is None
                        else prev_draft_state.version + 1
                    )
                )
                timing_src = (
                    grievance_draft
                    if grievance_draft is not None
                    else (meta_draft if not applied_patch_to_active else None)
                )
                next_draft_state = GrievanceDraftProgressState(
                    draft_id=next_draft_id_val,
                    version=next_version,
                    label=next_label_val,
                    active=still_collecting,
                    stage=next_stage,
                    lifecycle_stage=lifecycle_stage,
                    evidence_policy=computed_evidence_policy,
                    evidence_status=ev_status,  # type: ignore[arg-type]
                    qa_rounds=min(prev_draft_state.qa_rounds + 1, 20),
                    category_id=next_cat_id,
                    category_name=next_cat_name,
                    subcategory=next_subcat,
                    department_name=next_dept_name,
                    district_name=prev_draft_state.district_name,
                    jurisdiction_id="" if clear_loc else verified_jur_val,
                    taluka_name="" if clear_loc else verified_tal_val,
                    locality=(
                        ""
                        if clear_loc
                        else (verified_loc_val or safe_confirmed_gps_addr)
                    ),
                    latitude=None if clear_implausible_loc else gps_lat,
                    longitude=None if clear_implausible_loc else gps_lng,
                    accuracy_metres=None if clear_implausible_loc else gps_acc,
                    location_captured_at=None if clear_implausible_loc else gps_ts,
                    location_source=resolved_location_source,  # type: ignore[arg-type]
                    location_confirmed=resolved_location_confirmed,
                    incident_date=sanitize_incident_date_value(
                        (timing_src.incident_date if timing_src else None)
                        or prev_draft_state.incident_date
                    ),
                    incident_duration=sanitize_incident_duration_value(
                        (timing_src.incident_duration if timing_src else None)
                        or prev_draft_state.incident_duration
                    ),
                    reference_number=(
                        (timing_src.reference_number if timing_src else "")
                        or prev_draft_state.reference_number
                    ),
                    desired_outcome=(
                        (timing_src.desired_outcome if timing_src else "")
                        or prev_draft_state.desired_outcome
                    ),
                    sensitive=prev_draft_state.sensitive,
                    identity_hiding=prev_draft_state.identity_hiding,
                    attachment_ids=draft_att_ids[:10],
                    submission_ref=prev_draft_state.submission_ref,
                    missing_fields=[],
                    known_facts=merged_facts,
                    source_message_ids=merged_msg_ids,
                )
                recomputed_missing = recompute_draft_missing_fields(
                    next_draft_state,
                    llm_missing_fields=(
                        None
                        if (
                            suppressed_source_preview_for_new_draft
                            or created_fresh_draft_this_turn
                            or bool(patches)
                        )
                        else list(llm_response.missing_fields[:12])
                    ),
                    blocked_for_coherence=blocked_for_coherence,
                    coherence_fields=(
                        list(coherence_verdict_out.problematic_fields)
                        if (blocked_for_coherence and coherence_verdict_out is not None)
                        else None
                    ),
                )
                next_draft_state = next_draft_state.model_copy(
                    update={
                        "missing_fields": recomputed_missing,
                        "label": next_draft_state.label or derive_draft_label(next_draft_state),
                    }
                )
                next_drafts[next_draft_id_val] = next_draft_state
                if next_draft_id_val not in next_draft_order:
                    next_draft_order.append(next_draft_id_val)
                next_active_task: Literal["none", "grievance_drafting", "ui_guidance"] = (
                    "grievance_drafting" if still_collecting else "none"
                )
        else:
            next_draft_state = (
                prev_draft_state
                if intent_id
                in {
                    "support.personal_grievance_status",
                    "support.human_handoff",
                    "support.callback_request",
                }
                else GrievanceDraftProgressState()
            )
            next_active_task = (
                "ui_guidance"
                if dynamic_guide_action is not None
                or next_guidance_state.status in {"GUIDING", "WAITING_FOR_USER"}
                else (session.conversation_state.active_task if next_draft_state.active else "none")
            )

        # Pre-commit validation: verify persisted draft invariants and ensure reply never
        # claims an update/completion succeeded when a patch was rejected or ambiguous.
        next_drafts, final_reply, force_clarify_ambiguous = (
            _validate_persisted_drafts_before_commit(
                drafts=next_drafts,
                active_draft_id=next_active_draft_id,
                rejected_events=rejected_patch_events,
                reply=final_reply,
                locale=llm_response.language,
            )
        )
        if next_active_draft_id and next_active_draft_id in next_drafts:
            next_draft_state = next_drafts[next_active_draft_id]
        if auto_forked_new_issue:
            grievance_draft = None
            client_action = "none"
            short_issue = current_turn_text.strip()[:160]
            if llm_response.language == "hi":
                final_reply = (
                    f"मैंने आपका पिछला ड्राफ्ट ('{auto_fork_prev_label}') अलग सहेज लिया है और "
                    f"नई समस्या \"{short_issue}\" के लिए नया ड्राफ्ट शुरू किया है। "
                    "कृपया बताएं कि यह नई समस्या कहाँ है और कब से हो रही है?"
                )
            elif llm_response.language == "mr":
                final_reply = (
                    f"मी तुमचा मागील मसुदा ('{auto_fork_prev_label}') वेगळा जतन केला आहे आणि "
                    f"नवीन समस्येसाठी (\"{short_issue}\") नवीन मसुदा सुरू केला आहे. "
                    "कृपया ही नवीन समस्या नेमकी कुठे आहे आणि कधीपासून सुरू आहे ते सांगा?"
                )
            else:
                final_reply = (
                    f"I kept your earlier draft ('{auto_fork_prev_label}') saved separately "
                    f"and started a new draft for: \"{short_issue}\". "
                    "Please tell me the exact location (or confirm if it is the same place) "
                    "and how long this new issue has been happening."
                )
        if force_clarify_ambiguous:
            grievance_draft = None
            client_action = "none"

        attach_uploaded_files_to_form = False
        turn_attachments = state.get("turn_attachments", [])
        merged_attachments = state.get(
            "merged_attachments", list(session.conversation_state.session_attachments)
        )
        # Never attach files belonging to a different draft!
        attachable_session_files = [
            a
            for a in merged_attachments
            if a.attachable_to_form
            and (not a.draft_id or not next_active_draft_id or a.draft_id == next_active_draft_id)
        ]
        turn_is_receipt_only = bool(turn_attachments) and all(
            a.attachment_purpose == "receipt_status" for a in turn_attachments
        )
        if (
            (grievance_draft is not None and grievance_draft.ready_to_prefill)
            or client_action == "prefill_grievance_form"
        ) and not turn_is_receipt_only:
            if llm_response.attach_uploaded_files_to_form or attachable_session_files:
                attach_uploaded_files_to_form = True

        failed_or_rejected = [
            att for att in turn_attachments if att.analysis_status in {"failed", "rejected"}
        ]
        if failed_or_rejected:
            failed_details = "; ".join(
                f"{att.filename}: {att.error_reason or 'could not be processed'}"
                for att in failed_or_rejected
            )
            final_reply = (
                f"{final_reply.rstrip()}\n\n"
                f"Note on attached files: I could not automatically process/attach "
                f"{failed_details}. Please upload those file(s) manually in the Evidence "
                "Attachments section on the form."
            )

        # B09: Lightweight pre-return validation (zero extra LLM call)
        validated = validate_and_reconcile_turn_response(
            reply=final_reply,
            locale=llm_response.language,
            client_action=client_action,
            grievance_draft=grievance_draft,
            has_draft_preview_visible=bool(
                grievance_draft is not None and grievance_draft.ready_to_prefill
            ),
            location_confirmed=resolved_location_confirmed,
            dynamic_guide_action=dynamic_guide_action,
            page_observation=payload.page_observation,
            is_drafting_turn=bool(
                has_draft_signal
                and (client_action != "none" or next_draft_state.stage == "gathering_info")
                and not consulted_nav
            ),
        )
        final_reply = validated.reply
        dynamic_guide_action = validated.dynamic_guide_action

        public_information_payload: dict[str, Any] | None = None
        for output in tool_outputs:
            pub_info = output.get("public_information")
            if isinstance(pub_info, dict):
                public_information_payload = pub_info
                break

        # Reconcile multi-intent list & produce coverage report (no extra LLM call).
        resolved_intents: list[RequestIntentItem] = []
        raw_intents = (
            list(llm_response.intents)
            if llm_response.intents
            else [
                RequestIntentItem(
                    intent_id="req_1",
                    intent_type=intent_id,
                    requested_action="",
                    status=(
                        "declined_unsupported"
                        if intent_id == "support.unsupported"
                        else (
                            "needs_clarification"
                            if llm_response.clarification_needed
                            else "executed"
                        )
                    ),
                )
            ]
        )
        for item in raw_intents:
            st = item.status
            if item.requires_auth and state.get("citizen") is None:
                st = "blocked_auth"
            elif st == "pending":
                st = (
                    "declined_unsupported"
                    if item.intent_type == "support.unsupported"
                    else (
                        "needs_clarification" if llm_response.clarification_needed else "executed"
                    )
                )
            resolved_intents.append(item.model_copy(update={"status": st}))

        already_known_fields: set[str] = set()
        if next_draft_state.location_confirmed and (
            next_draft_state.locality or next_draft_state.taluka_name
        ):
            already_known_fields.add("location")
        if next_draft_state.incident_duration:
            already_known_fields.add("incident_duration")
        if next_draft_state.desired_outcome:
            already_known_fields.add("desired_outcome")
        coverage_report = evaluate_turn_coverage_and_consistency(
            intents=resolved_intents,
            reply=final_reply,
            active_draft_id=next_active_draft_id,
            location_confirmed=resolved_location_confirmed,
            location_source=resolved_location_source,
            submission_ref=next_draft_state.submission_ref,
            grievance_draft=grievance_draft,
            already_known_fields=already_known_fields,
            asked_missing_fields=list(next_draft_state.missing_fields),
        )

        return {
            "final_reply": final_reply,
            "deduped_actions": deduped_actions,
            "active_ref": active_ref,
            "dynamic_guide_action": dynamic_guide_action,
            "next_guidance_state": next_guidance_state,
            "next_active_task": next_active_task,
            "next_draft_state": next_draft_state,
            "next_active_draft_id": next_active_draft_id,
            "next_drafts": next_drafts,
            "next_draft_order": next_draft_order,
            "resolved_intents": resolved_intents,
            "coverage_report": coverage_report,
            "stale_ignored": stale_ignored,
            "client_action": client_action,
            "grievance_draft": grievance_draft,
            "attach_uploaded_files_to_form": attach_uploaded_files_to_form,
            "public_information": public_information_payload,
        }

    async def _node_commit_turn(self, state: SupportTurnGraphState) -> dict[str, Any]:
        """Atomically persist conversation turn, tool summaries, AND updated guidance_state."""
        session = state["session"]
        locale = state["locale"]
        now = state["now"]
        trace_id = state["trace_id"]
        auth_state = state["auth_state"]
        user_msg_record = state["user_msg_record"]
        terminal_kind = state.get("terminal_kind", "none")

        if terminal_kind in {"emergency", "injection"}:
            intent_id = state["intent_id"]
            reply_text = state["final_reply"]
            assistant_msg = SupportMessageRecord(
                message_id=uuid.uuid4(),
                session_id=session.session_id,
                turn_index=len(session.messages) + 1,
                role="assistant",
                content=reply_text,
                language=locale,
                intent=intent_id,
                created_at=now,
            )
            next_state = self._memory.update_state(
                session.conversation_state,
                intent=intent_id,
                clarification_needed=False,
                language=locale,
            )
            self._sessions.append_turn_messages(
                session,
                new_messages=[user_msg_record, assistant_msg],
                updated_state=next_state,
                preferred_language=locale,
                now=now,
            )
            return {
                "response": SupportMessageResponse(
                    message_id=assistant_msg.message_id,
                    session_id=session.session_id,
                    intent=intent_id,
                    confidence_band="high",
                    clarification_needed=False,
                    reply=reply_text,
                    language=locale,
                    suggested_actions=state.get("deduped_actions", []),
                    emergency_bypass_triggered=(terminal_kind == "emergency"),
                    trace_id=trace_id,
                )
            }

        llm_response = state["llm_response"]
        intent_id = state["intent_id"]
        citations = state.get("citations", [])
        tool_summaries = state.get("tool_summaries", [])
        final_reply = state["final_reply"]
        next_guidance_state = state["next_guidance_state"]

        assistant_msg = SupportMessageRecord(
            message_id=uuid.uuid4(),
            session_id=session.session_id,
            turn_index=len(session.messages) + 1,
            role="assistant",
            content=final_reply,
            language=llm_response.language,
            intent=intent_id,
            citations=citations,
            tool_calls_summary=tool_summaries,
            created_at=now,
        )
        next_state = self._memory.update_state(
            session.conversation_state,
            intent=intent_id,
            clarification_needed=llm_response.clarification_needed,
            language=llm_response.language,
            active_grievance_ref=state.get("active_ref"),
            guidance_state=next_guidance_state,
            active_task=state.get("next_active_task"),
            draft_state=state.get("next_draft_state"),
            active_draft_id=state.get("next_active_draft_id"),
            drafts=state.get("next_drafts"),
            draft_order=state.get("next_draft_order"),
            last_turn_request_id=state["payload"].request_id,
            last_turn_intents=state.get("resolved_intents"),
            session_attachments=state.get("merged_attachments"),
        )
        self._sessions.append_turn_messages(
            session,
            new_messages=[user_msg_record, assistant_msg],
            updated_state=next_state,
            preferred_language=llm_response.language,
            now=now,
        )

        draft_summaries: list[GrievanceDraftSummary] = build_draft_summaries(next_state)
        elapsed_ms = (
            int((time.perf_counter() - state["started_at"]) * 1000)
            if state.get("started_at")
            else 0
        )
        self._telemetry.emit(
            "support.turn.profile",
            outcome="success",
            trace_id=trace_id,
            safe_dimensions={
                "elapsed_ms": elapsed_ms,
                "tool_count": len(tool_summaries),
                "intent_count": len(state.get("resolved_intents") or []),
                "draft_count": len(draft_summaries),
                "stale_ignored": bool(state.get("stale_ignored")),
            },
        )
        self._telemetry.emit(
            "support.response.generated",
            outcome="unresolved" if llm_response.clarification_needed else "success",
            trace_id=trace_id,
            safe_dimensions={
                "intent": intent_id,
                "locale": llm_response.language,
                "auth_state": auth_state,
                "tool_count": len(tool_summaries),
                "citations_count": len(citations),
                "provider_used": state.get("provider_used"),
                "fallback_used": state.get("fallback_used", False),
            },
        )

        next_ds = state.get("next_draft_state")
        return {
            "response": SupportMessageResponse(
                message_id=assistant_msg.message_id,
                session_id=session.session_id,
                intent=intent_id,
                confidence_band=llm_response.confidence_band,
                clarification_needed=llm_response.clarification_needed,
                reply=final_reply,
                language=llm_response.language,
                citations=citations,
                suggested_actions=state.get("deduped_actions", []),
                tool_executions=tool_summaries,
                guide_instruction=None,
                dynamic_guide_action=state.get("dynamic_guide_action"),
                guidance_state=next_guidance_state,
                grievance_draft=state.get("grievance_draft"),
                draft_state=next_ds,
                active_draft_id=next_state.active_draft_id,
                draft_version=next_ds.version if next_ds is not None else None,
                draft_summaries=draft_summaries,
                intents=state.get("resolved_intents") or [],
                request_id=state["payload"].request_id,
                stale_ignored=bool(state.get("stale_ignored")),
                coverage_report=state.get("coverage_report"),
                client_action=state.get("client_action", "none"),
                attach_uploaded_files_to_form=state.get("attach_uploaded_files_to_form", False),
                attachments=state.get("turn_attachments", []),
                public_information=state.get("public_information"),
                emergency_bypass_triggered=False,
                handoff_recommended=llm_response.handoff_recommended,
                provider_used=state.get("provider_used"),
                model_used=state.get("model_used"),
                fallback_used=state.get("fallback_used", False),
                trace_id=trace_id,
            )
        }

    async def run_turn(
        self,
        *,
        session: SupportSessionRecord,
        citizen: AuthenticatedCitizen | None,
        payload: SendSupportMessageRequest,
        locale: SupportedLocale,
        auth_state: str,
        trace_id: str,
        now: datetime,
        user_msg_record: SupportMessageRecord,
        attachment_batch: AttachmentBatchAnalysis | None = None,
    ) -> SupportMessageResponse:
        config = {"configurable": {"thread_id": f"turn:{session.session_id}"}}
        result = await self._graph.ainvoke(
            {
                "session": session,
                "citizen": citizen,
                "payload": payload,
                "locale": locale,
                "auth_state": auth_state,
                "trace_id": trace_id,
                "now": now,
                "user_msg_record": user_msg_record,
                "attachment_batch": attachment_batch,
                "started_at": time.perf_counter(),
            },
            config=config,
        )
        return result["response"]


__all__ = [
    "GuidanceLoopGraphState",
    "GuidanceLoopLangGraphRunner",
    "SupportTurnGraphState",
    "SupportTurnLangGraphRunner",
    "_detect_loading_state",
    "_format_live_elements_prompt",
    "_synthesize_grievance_draft",
]
