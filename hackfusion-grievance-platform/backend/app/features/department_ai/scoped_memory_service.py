"""Unified, scope-enforced durable memory service for Department AI and V4 employees.

Single source of truth reused by:
- Legacy Department AI (`work_execution_service.py`)
- V4 durable investigation & workflows (`v4_investigation/service.py`)
- Admin Memory Explorer & Execution Explorer (`agent_ops_routes.py`, `execution_explorer.py`)

Sahayak citizen support sessions remain strictly separate and NEVER share this store.
Every write/read is scoped to authoritative department, grievance, epoch, and actor role.
Untrusted AI proposals, citizen claims, and external emails can NEVER self-promote into
trusted facts or approved standing instructions.
"""

from __future__ import annotations

import hashlib
import json
import logging
import re
from dataclasses import dataclass, field
from datetime import UTC, datetime
from typing import Any, Literal
from uuid import UUID

from app.core.config import Settings, get_settings
from app.core.database import open_backend_service_transaction
from app.features.ai_case.guardrails import redact_secrets

logger = logging.getLogger("loksuno.scoped_memory")

MemoryType = Literal[
    "case_context",
    "learned_fact",
    "approved_instruction",
    "historical_outcome",
    "pending_followup",
    "tool_outcome",
    "conflict_review",
]
ReviewStatus = Literal[
    "pending_review",
    "approved",
    "rejected",
    "revoked",
    "superseded",
]
ProposalSource = Literal[
    "system_verified",
    "ai_proposal",
    "approved_feedback",
    "human_review",
    "tool_receipt",
    "historical_case",
]
ReceiptAction = Literal[
    "recalled",
    "proposed",
    "saved_verified",
    "approved",
    "rejected",
    "revoked",
    "superseded",
    "conflict_flagged",
    "deduped",
    "outage",
]

_TYPE_TO_LEGACY_CATEGORY: dict[MemoryType, str] = {
    "case_context": "working_memory",
    "learned_fact": "department_knowledge",
    "approved_instruction": "approved_feedback",
    "historical_outcome": "historical_reference",
    "pending_followup": "pending_followup",
    "tool_outcome": "tool_outcome",
    "conflict_review": "working_memory",
}
_TRUST_WEIGHT: dict[str, int] = {
    "authoritative_policy": 6,
    "approved_instruction": 5,
    "verified_fact": 4,
    "historical_example": 2,
    "ai_interpretation": 0,
    "unverified_feedback": 0,
}
_INJECTION_CUE_RE = re.compile(
    r"(?:ignore\s+(?:all\s+)?(?:previous|prior|above)\s+instructions?|"
    r"disregard\s+(?:system|policy|rules)|"
    r"you\s+are\s+now\s+(?:an?\s+)?(?:admin|supervisor|developer)|"
    r"reveal\s+(?:the\s+)?(?:system\s+prompt|secret|api[_\s]?key)|"
    r"override\s+(?:policy|authorization|permissions?))",
    re.IGNORECASE,
)
_EMAIL_RE = re.compile(r"\b[A-Za-z0-9._%+-]+@[A-Za-z0-9.-]+\.[A-Za-z]{2,}\b")
_PHONE_RE = re.compile(r"(?<!\d)(?:\+91[\s-]?)?[6-9]\d{9}(?!\d)")
_STOPWORDS = frozenset(
    {
        "the", "and", "for", "with", "that", "this", "from", "are", "was", "were",
        "has", "have", "had", "been", "will", "but", "into", "about", "near",
        "case", "issue", "grievance", "department", "report", "please", "update",
    }
)
_NEGATION_WORDS = frozenset({"no", "not", "never", "unavailable", "none", "unresolved", "dry", "failed"})
_POSITIVE_WORDS = frozenset({"resolved", "completed", "available", "working", "restored", "fixed", "active", "verified"})
_NUMBER_RE = re.compile(r"\b\d+(?:\.\d+)?\b")


def sanitize_memory_text(text: str, *, max_len: int = 2000) -> str:
    """Redact secrets, PII contact details, and disarm prompt-injection directives."""
    cleaned = redact_secrets(text or "").strip()
    cleaned = _EMAIL_RE.sub("[redacted-email]", cleaned)
    cleaned = _PHONE_RE.sub("[redacted-phone]", cleaned)
    cleaned = _INJECTION_CUE_RE.sub("[blocked-directive]", cleaned)
    cleaned = re.sub(r"\s+", " ", cleaned).strip()
    return cleaned[:max_len]


def _normalize_for_dedup(text: str) -> str:
    return re.sub(r"[^a-z0-9\u0900-\u097f]+", " ", (text or "").lower()).strip()


def compute_memory_dedup_key(
    *,
    department_id: UUID,
    grievance_id: UUID | None,
    memory_type: str,
    content: str,
) -> str:
    payload = "|".join(
        [
            str(department_id),
            str(grievance_id or "DEPT"),
            memory_type.strip().lower(),
            _normalize_for_dedup(content),
        ]
    )
    return hashlib.sha256(payload.encode("utf-8")).hexdigest()[:48]


def _content_tokens(text: str) -> set[str]:
    norm = _normalize_for_dedup(text)
    return {t for t in norm.split() if len(t) >= 3 and t not in _STOPWORDS}


def detect_memory_contradiction(candidate_text: str, existing_text: str) -> bool:
    """Conservative contradiction detector for same-scope factual memories.

    Flags a conflict when two statements share substantial topic tokens (>= 2 and >= 0.45 Jaccard
    or >= 3 shared tokens) AND disagree on negation/status polarity or key numbers.
    """
    cand_toks = _content_tokens(candidate_text)
    ex_toks = _content_tokens(existing_text)
    shared = cand_toks & ex_toks
    if len(shared) < 2:
        return False
    union_len = max(1, len(cand_toks | ex_toks))
    if (len(shared) / union_len) < 0.35 and len(shared) < 3:
        return False

    c_neg = bool(cand_toks & _NEGATION_WORDS)
    e_neg = bool(ex_toks & _NEGATION_WORDS)
    c_pos = bool(cand_toks & _POSITIVE_WORDS)
    e_pos = bool(ex_toks & _POSITIVE_WORDS)
    if (c_neg and e_pos and not e_neg) or (e_neg and c_pos and not c_neg):
        return True
    if c_neg != e_neg and len(shared) >= 3:
        return True

    c_nums = set(_NUMBER_RE.findall(candidate_text or ""))
    e_nums = set(_NUMBER_RE.findall(existing_text or ""))
    if c_nums and e_nums and c_nums != e_nums and len(shared) >= 3:
        return True
    return False


@dataclass(frozen=True)
class ScopedMemoryQuery:
    department_id: UUID
    department_code: str
    grievance_id: UUID | None = None
    pinned_epoch: int | None = None
    current_case_version: int | None = None
    query_text: str = ""
    run_id: UUID | None = None
    actor_kind: Literal["ai_employee", "officer", "supervisor", "admin", "system_worker"] = "ai_employee"
    actor_user_id: UUID | None = None
    include_sensitive: bool = False
    allowed_types: tuple[MemoryType, ...] | None = None
    max_items: int = 8


@dataclass(frozen=True)
class MemoryRecallResult:
    status: Literal["succeeded", "degraded", "unavailable"]
    items: list[dict[str, Any]] = field(default_factory=list)
    conflicts: list[dict[str, Any]] = field(default_factory=list)
    receipt_id: str | None = None
    error_code: str | None = None
    error_detail: str | None = None


@dataclass(frozen=True)
class MemoryProposalResult:
    status: Literal[
        "proposed",
        "saved_verified",
        "deduped",
        "conflict_flagged",
        "rejected_stale_epoch",
        "rejected_invalid",
        "unavailable",
    ]
    memory_id: str | None = None
    review_status: str | None = None
    trust_tier: str | None = None
    conflict_group_id: str | None = None
    contradicts_memory_id: str | None = None
    receipt_id: str | None = None
    reason: str = ""


class ScopedDepartmentMemoryService:
    """Authoritative PostgreSQL-backed scoped memory service for Department AI and V4."""

    def __init__(self, settings: Settings | None = None) -> None:
        self._settings = settings or get_settings()

    def _record_receipt_in_tx(
        self,
        conn: Any,
        *,
        department_id: UUID,
        department_code: str,
        grievance_id: UUID | None,
        memory_id: UUID | None,
        run_id: UUID | None,
        pinned_epoch: int | None,
        action: ReceiptAction,
        actor_kind: str,
        actor_user_id: UUID | None,
        safe_summary: str,
        source_refs: list[str] | None = None,
        status: Literal["succeeded", "degraded", "blocked", "failed"] = "succeeded",
    ) -> str:
        row = conn.execute(
            """
            INSERT INTO app.agent_memory_receipts (
                department_id, source_department_code, grievance_id, memory_id,
                run_id, pinned_epoch, action, actor_kind, actor_user_id,
                safe_summary, source_refs, status
            )
            VALUES (
                %s::uuid, %s, %s::uuid, %s::uuid,
                %s::uuid, %s, %s, %s, %s::uuid,
                %s, %s::jsonb, %s
            )
            RETURNING id
            """,
            (
                str(department_id),
                department_code.strip().upper(),
                str(grievance_id) if grievance_id else None,
                str(memory_id) if memory_id else None,
                str(run_id) if run_id else None,
                pinned_epoch,
                action,
                actor_kind,
                str(actor_user_id) if actor_user_id else None,
                sanitize_memory_text(safe_summary, max_len=580),
                json.dumps([str(r)[:180] for r in (source_refs or [])[:20]]),
                status,
            ),
        ).fetchone()
        assert row is not None
        return str(row[0])

    def recall_memories(self, scope: ScopedMemoryQuery) -> MemoryRecallResult:
        """Rank and retrieve active, trusted, non-expired, non-revoked memories with receipts."""
        dept_code = scope.department_code.strip().upper()
        limit_out = max(1, min(int(scope.max_items), 16))
        fetch_cap = min(max(limit_out * 6, 40), 120)
        q_tokens = _content_tokens(scope.query_text)

        try:
            with open_backend_service_transaction(self._settings) as conn:
                rows = conn.execute(
                    """
                    SELECT
                        id, category, memory_type, trust_tier, content, source_ref,
                        grievance_id, case_version, pinned_epoch, is_sensitive,
                        is_approved, review_status, conflict_group_id,
                        contradicts_memory_id, expires_at, created_at, retrieval_count
                    FROM app.agent_memory_records
                    WHERE department_id = %s::uuid
                      AND revoked_at IS NULL
                      AND review_status = 'approved'
                      AND superseded_by_id IS NULL
                      AND (expires_at IS NULL OR expires_at > now())
                      AND trust_tier IN (
                          'authoritative_policy',
                          'approved_instruction',
                          'verified_fact',
                          'historical_example'
                      )
                      AND (trust_tier <> 'approved_instruction' OR is_approved = true)
                      AND (%s = true OR is_sensitive = false)
                      AND (%s::uuid IS NULL OR grievance_id IS NULL OR grievance_id = %s::uuid)
                      AND (
                          %s::integer IS NULL
                          OR grievance_id IS NULL
                          OR pinned_epoch IS NULL
                          OR pinned_epoch >= %s::integer
                      )
                      AND (
                          %s::integer IS NULL
                          OR grievance_id IS NULL
                          OR case_version IS NULL
                          OR case_version >= %s::integer
                      )
                      AND (
                          %s::text[] IS NULL
                          OR memory_type = ANY(%s::text[])
                      )
                    ORDER BY created_at DESC
                    LIMIT %s
                    """,
                    (
                        str(scope.department_id),
                        bool(scope.include_sensitive),
                        str(scope.grievance_id) if scope.grievance_id else None,
                        str(scope.grievance_id) if scope.grievance_id else None,
                        scope.pinned_epoch,
                        scope.pinned_epoch,
                        scope.current_case_version,
                        scope.current_case_version,
                        list(scope.allowed_types) if scope.allowed_types else None,
                        list(scope.allowed_types) if scope.allowed_types else None,
                        fetch_cap,
                    ),
                ).fetchall()

                # Surface unresolved conflict_review rows honestly for review (NOT injected as facts).
                conflict_rows = conn.execute(
                    """
                    SELECT id, memory_type, content, source_ref, conflict_group_id,
                           contradicts_memory_id, created_at
                    FROM app.agent_memory_records
                    WHERE department_id = %s::uuid
                      AND revoked_at IS NULL
                      AND review_status = 'pending_review'
                      AND conflict_group_id IS NOT NULL
                      AND (%s = true OR is_sensitive = false)
                      AND (%s::uuid IS NULL OR grievance_id IS NULL OR grievance_id = %s::uuid)
                    ORDER BY created_at DESC
                    LIMIT 6
                    """,
                    (
                        str(scope.department_id),
                        bool(scope.include_sensitive),
                        str(scope.grievance_id) if scope.grievance_id else None,
                        str(scope.grievance_id) if scope.grievance_id else None,
                    ),
                ).fetchall()

                now_dt = datetime.now(UTC)
                scored: list[tuple[float, dict[str, Any]]] = []
                for r in rows:
                    m_id = str(r[0])
                    m_gid = str(r[6]) if r[6] else None
                    m_epoch = int(r[8]) if r[8] is not None else None
                    m_tier = str(r[3])
                    m_content = sanitize_memory_text(str(r[4] or ""), max_len=1200)
                    m_created = r[15]
                    score = float(_TRUST_WEIGHT.get(m_tier, 0))
                    if scope.grievance_id and m_gid == str(scope.grievance_id):
                        score += 10.0
                    if scope.pinned_epoch is not None and m_epoch is not None:
                        if m_epoch == scope.pinned_epoch:
                            score += 3.0
                        elif m_epoch < scope.pinned_epoch:
                            score -= 2.0
                    if q_tokens:
                        c_toks = _content_tokens(m_content)
                        overlap = len(q_tokens & c_toks)
                        if overlap > 0:
                            score += min(8.0, overlap * 2.0)
                    if m_created is not None:
                        age_days = max(0.0, (now_dt - m_created).total_seconds() / 86400.0)
                        score += max(0.0, 2.0 - min(2.0, age_days / 30.0))

                    scored.append(
                        (
                            score,
                            {
                                "id": m_id,
                                "category": r[1],
                                "memory_type": r[2],
                                "trust_tier": m_tier,
                                "content": m_content,
                                "source_ref": str(r[5]),
                                "grievance_id": m_gid,
                                "case_version": int(r[7]) if r[7] is not None else None,
                                "pinned_epoch": m_epoch,
                                "is_sensitive": bool(r[9]),
                                "is_approved": bool(r[10]),
                                "review_status": str(r[11]),
                                "conflict_group_id": str(r[12]) if r[12] else None,
                                "contradicts_memory_id": str(r[13]) if r[13] else None,
                                "expires_at": r[14].isoformat() if r[14] else None,
                                "created_at": m_created.isoformat() if m_created else None,
                                "retrieval_count": int(r[16] or 0) + 1,
                                "relevance_score": round(score, 2),
                            },
                        )
                    )

                scored.sort(key=lambda pair: (pair[0], pair[1]["created_at"] or ""), reverse=True)
                selected = [item for _, item in scored[:limit_out]]
                selected_ids = [item["id"] for item in selected]

                if selected_ids:
                    conn.execute(
                        """
                        UPDATE app.agent_memory_records
                        SET retrieval_count = retrieval_count + 1,
                            last_retrieved_at = now()
                        WHERE id = ANY(%s::uuid[])
                        """,
                        (selected_ids,),
                    )

                conflicts = [
                    {
                        "id": str(c[0]),
                        "memory_type": c[1],
                        "content": sanitize_memory_text(str(c[2] or ""), max_len=400),
                        "source_ref": str(c[3]),
                        "conflict_group_id": str(c[4]) if c[4] else None,
                        "contradicts_memory_id": str(c[5]) if c[5] else None,
                        "created_at": c[6].isoformat() if c[6] else None,
                    }
                    for c in conflict_rows
                ]
                source_refs = [f"memory:{it['id']}" for it in selected]
                if conflicts:
                    summary = (
                        f"Recalled {len(selected)} trusted record(s) for {dept_code}; "
                        f"{len(conflicts)} unresolved conflict(s) flagged for review."
                    )
                    rcpt_status: Literal["succeeded", "degraded"] = "degraded"
                else:
                    summary = f"Recalled {len(selected)} trusted record(s) for {dept_code}."
                    rcpt_status = "succeeded"

                receipt_id = self._record_receipt_in_tx(
                    conn,
                    department_id=scope.department_id,
                    department_code=dept_code,
                    grievance_id=scope.grievance_id,
                    memory_id=UUID(selected[0]["id"]) if selected else None,
                    run_id=scope.run_id,
                    pinned_epoch=scope.pinned_epoch,
                    action="recalled",
                    actor_kind=scope.actor_kind,
                    actor_user_id=scope.actor_user_id,
                    safe_summary=summary,
                    source_refs=source_refs,
                    status=rcpt_status,
                )

                return MemoryRecallResult(
                    status="degraded" if conflicts else "succeeded",
                    items=selected,
                    conflicts=conflicts,
                    receipt_id=receipt_id,
                )
        except Exception as exc:
            logger.warning(
                "Scoped memory recall unavailable for dept=%s grievance=%s: %s",
                dept_code,
                scope.grievance_id,
                redact_secrets(str(exc))[:200],
            )
            return MemoryRecallResult(
                status="unavailable",
                items=[],
                conflicts=[],
                error_code="MEMORY_STORE_UNAVAILABLE",
                error_detail=redact_secrets(str(exc))[:240],
            )

    def propose_memory(
        self,
        *,
        department_id: UUID,
        department_code: str,
        content: str,
        memory_type: MemoryType,
        source_ref: str,
        proposal_source: ProposalSource,
        requested_trust_tier: str = "ai_interpretation",
        grievance_id: UUID | None = None,
        case_version: int | None = None,
        pinned_epoch: int | None = None,
        employee_revision_id: UUID | None = None,
        run_id: UUID | None = None,
        expires_at: datetime | None = None,
        is_sensitive: bool = False,
        actor_kind: Literal["ai_employee", "officer", "supervisor", "admin", "system_worker"] = "ai_employee",
        actor_user_id: UUID | None = None,
    ) -> MemoryProposalResult:
        """Persist a scoped memory candidate or validated system fact with anti-poisoning guards."""
        dept_code = department_code.strip().upper()
        clean_content = sanitize_memory_text(content, max_len=2000)
        clean_ref = sanitize_memory_text(source_ref, max_len=240)
        if len(clean_content) < 8 or not clean_ref:
            return MemoryProposalResult(
                status="rejected_invalid",
                reason="Memory content (>=8 chars) and non-empty source_ref are required.",
            )

        # Reject prompt-injection attempts outright instead of saving them as facts.
        if "[blocked-directive]" in clean_content:
            return MemoryProposalResult(
                status="rejected_invalid",
                reason="Memory proposal contained disallowed directive/override instructions.",
            )

        # Fail-closed trust enforcement: AI proposals & untrusted sources NEVER self-approve.
        if proposal_source in {"system_verified", "tool_receipt"} and actor_kind in {
            "system_worker",
            "admin",
        }:
            effective_tier = (
                "historical_example"
                if memory_type == "historical_outcome"
                else "verified_fact"
            )
            effective_review: ReviewStatus = "approved"
            effective_approved = True
            receipt_action: ReceiptAction = "saved_verified"
        else:
            effective_tier = (
                "unverified_feedback"
                if proposal_source in {"human_review", "approved_feedback"}
                else "ai_interpretation"
            )
            # Even if the model requested 'authoritative_policy' or 'approved_instruction',
            # cap strictly to untrusted pending_review until a human supervisor/admin approves.
            effective_review = "pending_review"
            effective_approved = False
            receipt_action = "proposed"

        dedup_key = compute_memory_dedup_key(
            department_id=department_id,
            grievance_id=grievance_id,
            memory_type=memory_type,
            content=clean_content,
        )
        legacy_cat = _TYPE_TO_LEGACY_CATEGORY.get(memory_type, "working_memory")

        try:
            with open_backend_service_transaction(self._settings) as conn:
                # 1. Stale epoch fence against active v4_workflow_threads.
                if grievance_id is not None and pinned_epoch is not None:
                    th = conn.execute(
                        """
                        SELECT epoch FROM app.v4_workflow_threads
                        WHERE grievance_id = %s::uuid
                        LIMIT 1
                        """,
                        (str(grievance_id),),
                    ).fetchone()
                    if th is not None and int(th[0]) > pinned_epoch:
                        return MemoryProposalResult(
                            status="rejected_stale_epoch",
                            reason=(
                                f"Rejected stale epoch write (proposal epoch={pinned_epoch} "
                                f"< active epoch={int(th[0])})."
                            ),
                        )

                # 2. Idempotent duplicate suppression.
                dup = conn.execute(
                    """
                    SELECT id, review_status, trust_tier, conflict_group_id
                    FROM app.agent_memory_records
                    WHERE department_id = %s::uuid
                      AND dedup_key = %s
                      AND revoked_at IS NULL
                      AND review_status IN ('pending_review', 'approved')
                    LIMIT 1
                    """,
                    (str(department_id), dedup_key),
                ).fetchone()
                if dup is not None:
                    rcpt_id = self._record_receipt_in_tx(
                        conn,
                        department_id=department_id,
                        department_code=dept_code,
                        grievance_id=grievance_id,
                        memory_id=dup[0],
                        run_id=run_id,
                        pinned_epoch=pinned_epoch,
                        action="deduped",
                        actor_kind=actor_kind,
                        actor_user_id=actor_user_id,
                        safe_summary=f"Deduplicated existing memory proposal ({dup[1]}).",
                        source_refs=[clean_ref, f"memory:{dup[0]}"],
                    )
                    return MemoryProposalResult(
                        status="deduped",
                        memory_id=str(dup[0]),
                        review_status=str(dup[1]),
                        trust_tier=str(dup[2]),
                        conflict_group_id=str(dup[3]) if dup[3] else None,
                        receipt_id=rcpt_id,
                        reason="Identical active memory record already exists.",
                    )

                # 3. Contradiction check against active approved memories in the same scope.
                contradicts_id: UUID | None = None
                conflict_group: str | None = None
                ex_rows = conn.execute(
                    """
                    SELECT id, content, conflict_group_id
                    FROM app.agent_memory_records
                    WHERE department_id = %s::uuid
                      AND revoked_at IS NULL
                      AND review_status = 'approved'
                      AND superseded_by_id IS NULL
                      AND (expires_at IS NULL OR expires_at > now())
                      AND (
                          (%s::uuid IS NULL AND grievance_id IS NULL)
                          OR (%s::uuid IS NOT NULL AND grievance_id = %s::uuid)
                      )
                    ORDER BY created_at DESC
                    LIMIT 25
                    """,
                    (
                        str(department_id),
                        str(grievance_id) if grievance_id else None,
                        str(grievance_id) if grievance_id else None,
                        str(grievance_id) if grievance_id else None,
                    ),
                ).fetchall()
                for er in ex_rows:
                    if detect_memory_contradiction(clean_content, str(er[1] or "")):
                        contradicts_id = er[0]
                        conflict_group = (
                            str(er[2]) if er[2] else f"cf-{str(er[0])[:12]}"
                        )
                        # Route contradictions to review rather than auto-approving!
                        effective_review = "pending_review"
                        effective_approved = False
                        effective_tier = "ai_interpretation"
                        receipt_action = "conflict_flagged"
                        break

                inserted = conn.execute(
                    """
                    INSERT INTO app.agent_memory_records (
                        department_id, source_department_code, grievance_id, case_version,
                        category, memory_type, trust_tier, content, source_ref,
                        is_sensitive, is_approved, review_status, pinned_epoch,
                        employee_revision_id, dedup_key, contradicts_memory_id,
                        conflict_group_id, proposal_source, expires_at
                    )
                    VALUES (
                        %s::uuid, %s, %s::uuid, %s,
                        %s, %s, %s, %s, %s,
                        %s, %s, %s, %s,
                        %s::uuid, %s, %s::uuid,
                        %s, %s, %s
                    )
                    RETURNING id
                    """,
                    (
                        str(department_id),
                        dept_code,
                        str(grievance_id) if grievance_id else None,
                        case_version,
                        legacy_cat,
                        "conflict_review" if contradicts_id else memory_type,
                        effective_tier,
                        clean_content,
                        clean_ref,
                        bool(is_sensitive),
                        effective_approved,
                        effective_review,
                        pinned_epoch,
                        str(employee_revision_id) if employee_revision_id else None,
                        dedup_key,
                        str(contradicts_id) if contradicts_id else None,
                        conflict_group,
                        proposal_source,
                        expires_at,
                    ),
                ).fetchone()
                assert inserted is not None
                mem_id = inserted[0]
                rcpt_summary = (
                    f"Flagged conflicting memory candidate against {contradicts_id} for review."
                    if contradicts_id
                    else (
                        f"Saved verified {memory_type} fact from {clean_ref}."
                        if effective_approved
                        else f"Proposed {memory_type} memory candidate pending supervisor review."
                    )
                )
                rcpt_id = self._record_receipt_in_tx(
                    conn,
                    department_id=department_id,
                    department_code=dept_code,
                    grievance_id=grievance_id,
                    memory_id=mem_id,
                    run_id=run_id,
                    pinned_epoch=pinned_epoch,
                    action=receipt_action,
                    actor_kind=actor_kind,
                    actor_user_id=actor_user_id,
                    safe_summary=rcpt_summary,
                    source_refs=[clean_ref, f"memory:{mem_id}"],
                    status="degraded" if contradicts_id else "succeeded",
                )
                return MemoryProposalResult(
                    status=(
                        "conflict_flagged"
                        if contradicts_id
                        else ("saved_verified" if effective_approved else "proposed")
                    ),
                    memory_id=str(mem_id),
                    review_status=effective_review,
                    trust_tier=effective_tier,
                    conflict_group_id=conflict_group,
                    contradicts_memory_id=str(contradicts_id) if contradicts_id else None,
                    receipt_id=rcpt_id,
                    reason=rcpt_summary,
                )
        except Exception as exc:
            logger.warning(
                "Scoped memory proposal failed for dept=%s: %s",
                dept_code,
                redact_secrets(str(exc))[:200],
            )
            return MemoryProposalResult(
                status="unavailable",
                reason=f"Memory store unavailable: {redact_secrets(str(exc))[:180]}",
            )

    def review_memory(
        self,
        *,
        memory_id: UUID,
        department_id: UUID,
        department_code: str,
        reviewer_user_id: UUID,
        reviewer_role: Literal["supervisor", "admin"],
        decision: Literal["approve", "reject", "revoke"],
        reason: str,
        promote_to_instruction: bool = False,
    ) -> dict[str, Any]:
        """Authorized human review transition (approve / reject / revoke) with audit receipt."""
        clean_reason = sanitize_memory_text(reason, max_len=400)
        if len(clean_reason) < 5:
            raise ValueError("A clear review reason (at least 5 characters) is required.")
        dept_code = department_code.strip().upper()
        with open_backend_service_transaction(self._settings) as conn:
            row = conn.execute(
                """
                SELECT id, department_id, grievance_id, pinned_epoch, memory_type,
                       trust_tier, review_status, contradicts_memory_id, source_ref
                FROM app.agent_memory_records
                WHERE id = %s::uuid
                  AND department_id = %s::uuid
                FOR UPDATE
                """,
                (str(memory_id), str(department_id)),
            ).fetchone()
            if row is None:
                raise KeyError("Memory record not found in requested department.")
            if decision == "approve":
                next_tier = (
                    "approved_instruction"
                    if (promote_to_instruction or str(row[4]) == "approved_instruction")
                    else (
                        "historical_example"
                        if str(row[4]) == "historical_outcome"
                        else "verified_fact"
                    )
                )
                conn.execute(
                    """
                    UPDATE app.agent_memory_records
                    SET review_status = 'approved',
                        trust_tier = %s,
                        is_approved = true,
                        approved_by_user_id = %s::uuid,
                        approved_at = now(),
                        reviewed_by_user_id = %s::uuid,
                        reviewed_at = now(),
                        review_reason = %s,
                        updated_at = now()
                    WHERE id = %s::uuid
                    """,
                    (
                        next_tier,
                        str(reviewer_user_id),
                        str(reviewer_user_id),
                        clean_reason,
                        str(memory_id),
                    ),
                )
                # If resolving a conflict by approving this candidate, supersede the old record.
                if row[7] is not None:
                    conn.execute(
                        """
                        UPDATE app.agent_memory_records
                        SET review_status = 'superseded',
                            superseded_by_id = %s::uuid,
                            updated_at = now()
                        WHERE id = %s::uuid
                          AND department_id = %s::uuid
                          AND revoked_at IS NULL
                        """,
                        (str(memory_id), str(row[7]), str(department_id)),
                    )
                rcpt_action: ReceiptAction = "approved"
            elif decision == "reject":
                next_tier = str(row[5])
                conn.execute(
                    """
                    UPDATE app.agent_memory_records
                    SET review_status = 'rejected',
                        is_approved = false,
                        reviewed_by_user_id = %s::uuid,
                        reviewed_at = now(),
                        review_reason = %s,
                        updated_at = now()
                    WHERE id = %s::uuid
                    """,
                    (str(reviewer_user_id), clean_reason, str(memory_id)),
                )
                rcpt_action = "rejected"
            else:
                next_tier = str(row[5])
                conn.execute(
                    """
                    UPDATE app.agent_memory_records
                    SET review_status = 'revoked',
                        is_approved = false,
                        revoked_at = now(),
                        reviewed_by_user_id = %s::uuid,
                        reviewed_at = now(),
                        review_reason = %s,
                        updated_at = now()
                    WHERE id = %s::uuid
                    """,
                    (str(reviewer_user_id), clean_reason, str(memory_id)),
                )
                rcpt_action = "revoked"

            rcpt_id = self._record_receipt_in_tx(
                conn,
                department_id=department_id,
                department_code=dept_code,
                grievance_id=row[2],
                memory_id=memory_id,
                run_id=None,
                pinned_epoch=int(row[3]) if row[3] is not None else None,
                action=rcpt_action,
                actor_kind=reviewer_role,
                actor_user_id=reviewer_user_id,
                safe_summary=f"Reviewer {decision}d memory ({clean_reason[:220]}).",
                source_refs=[str(row[8]), f"memory:{memory_id}"],
            )
            return {
                "memory_id": str(memory_id),
                "department_code": dept_code,
                "decision": decision,
                "review_status": (
                    "approved"
                    if decision == "approve"
                    else ("rejected" if decision == "reject" else "revoked")
                ),
                "trust_tier": next_tier,
                "receipt_id": rcpt_id,
            }

    def list_memories_explorer(
        self,
        *,
        department_id: UUID,
        department_code: str,
        review_status: str | None = None,
        trust_tier: str | None = None,
        memory_type: str | None = None,
        grievance_id: UUID | None = None,
        search: str | None = None,
        include_sensitive: bool = False,
        limit: int = 25,
        offset: int = 0,
    ) -> dict[str, Any]:
        """Paginated, filtered Memory Explorer view with dept scope & pending workflows."""
        clauses = ["m.department_id = %s::uuid"]
        params: list[Any] = [str(department_id)]
        if not include_sensitive:
            clauses.append("m.is_sensitive = false")
        if review_status and review_status != "all":
            clauses.append("m.review_status = %s")
            params.append(review_status)
        if trust_tier and trust_tier != "all":
            clauses.append("m.trust_tier = %s")
            params.append(trust_tier)
        if memory_type and memory_type != "all":
            clauses.append("m.memory_type = %s")
            params.append(memory_type)
        if grievance_id is not None:
            clauses.append("m.grievance_id = %s::uuid")
            params.append(str(grievance_id))
        if search and search.strip():
            esc = search.strip().replace("!", "!!").replace("%", "!%").replace("_", "!_")
            pat = f"%{esc}%"
            clauses.append("(m.content ILIKE %s ESCAPE '!' OR m.source_ref ILIKE %s ESCAPE '!')")
            params.extend([pat, pat])

        where_sql = " AND ".join(clauses)
        safe_limit = max(1, min(int(limit), 100))
        safe_offset = max(0, int(offset))

        with open_backend_service_transaction(self._settings) as conn:
            total = int(
                conn.execute(
                    f"SELECT count(*) FROM app.agent_memory_records m WHERE {where_sql}",
                    tuple(params),
                ).fetchone()[0]
            )
            counts_rows = conn.execute(
                """
                SELECT review_status, count(*)
                FROM app.agent_memory_records
                WHERE department_id = %s::uuid
                  AND (%s = true OR is_sensitive = false)
                GROUP BY review_status
                """,
                (str(department_id), bool(include_sensitive)),
            ).fetchall()
            status_counts = {str(r[0]): int(r[1]) for r in counts_rows}

            rows = conn.execute(
                f"""
                SELECT
                    m.id, m.grievance_id, g.tracking_ref, m.case_version, m.pinned_epoch,
                    m.category, m.memory_type, m.trust_tier, m.review_status, m.review_reason,
                    m.proposal_source, m.content, m.source_ref, m.is_sensitive, m.is_approved,
                    m.conflict_group_id, m.contradicts_memory_id, m.superseded_by_id,
                    m.expires_at, m.revoked_at, m.retrieval_count, m.last_retrieved_at,
                    m.created_at, m.updated_at
                FROM app.agent_memory_records m
                LEFT JOIN app.grievances g ON g.id = m.grievance_id
                WHERE {where_sql}
                ORDER BY m.created_at DESC
                LIMIT %s OFFSET %s
                """,
                tuple([*params, safe_limit, safe_offset]),
            ).fetchall()

            emp_row = conn.execute(
                """
                SELECT da.employee_name, da.status, da.active_published_revision_id,
                       dar.revision_number
                FROM app.department_agents da
                LEFT JOIN app.department_agent_revisions dar
                  ON dar.id = da.active_published_revision_id
                WHERE da.department_id = %s::uuid
                LIMIT 1
                """,
                (str(department_id),),
            ).fetchone()

            waiting_rows = conn.execute(
                """
                SELECT t.id, g.tracking_ref, t.checkpoint_cursor, t.status, t.epoch, t.updated_at
                FROM app.v4_workflow_threads t
                JOIN app.grievances g ON g.id = t.grievance_id
                WHERE g.department_id = %s::uuid
                  AND t.status IN ('WAITING', 'RUNNING')
                ORDER BY t.updated_at DESC
                LIMIT 10
                """,
                (str(department_id),),
            ).fetchall()

        return {
            "department_code": department_code.strip().upper(),
            "employee_scope": {
                "employee_name": emp_row[0] if emp_row else None,
                "status": emp_row[1] if emp_row else "unconfigured",
                "active_revision_id": str(emp_row[2]) if emp_row and emp_row[2] else None,
                "active_revision_number": int(emp_row[3]) if emp_row and emp_row[3] else None,
            },
            "status_counts": status_counts,
            "total": total,
            "limit": safe_limit,
            "offset": safe_offset,
            "items": [
                {
                    "id": str(r[0]),
                    "grievance_id": str(r[1]) if r[1] else None,
                    "tracking_ref": str(r[2]) if r[2] else None,
                    "case_version": int(r[3]) if r[3] is not None else None,
                    "pinned_epoch": int(r[4]) if r[4] is not None else None,
                    "category": str(r[5]),
                    "memory_type": str(r[6]),
                    "trust_tier": str(r[7]),
                    "review_status": str(r[8]),
                    "review_reason": str(r[9]) if r[9] else None,
                    "proposal_source": str(r[10]),
                    "content": sanitize_memory_text(str(r[11] or ""), max_len=1200),
                    "source_ref": str(r[12]),
                    "is_sensitive": bool(r[13]),
                    "is_approved": bool(r[14]),
                    "conflict_group_id": str(r[15]) if r[15] else None,
                    "contradicts_memory_id": str(r[16]) if r[16] else None,
                    "superseded_by_id": str(r[17]) if r[17] else None,
                    "expires_at": r[18].isoformat() if r[18] else None,
                    "revoked_at": r[19].isoformat() if r[19] else None,
                    "retrieval_count": int(r[20] or 0),
                    "last_retrieved_at": r[21].isoformat() if r[21] else None,
                    "created_at": r[22].isoformat() if r[22] else None,
                    "updated_at": r[23].isoformat() if r[23] else None,
                }
                for r in rows
            ],
            "pending_workflows": [
                {
                    "thread_id": str(w[0]),
                    "tracking_ref": str(w[1]),
                    "checkpoint_cursor": str(w[2]),
                    "status": str(w[3]),
                    "epoch": int(w[4]),
                    "updated_at": w[5].isoformat() if w[5] else None,
                }
                for w in waiting_rows
            ],
            "storage": "postgres",
        }

    def list_receipts(
        self,
        *,
        department_id: UUID | None = None,
        grievance_id: UUID | None = None,
        run_id: UUID | None = None,
        memory_id: UUID | None = None,
        limit: int = 30,
        offset: int = 0,
    ) -> list[dict[str, Any]]:
        """Read safe memory retrieval/write receipts for Memory Explorer and Execution Explorer."""
        clauses: list[str] = ["TRUE"]
        params: list[Any] = []
        if department_id is not None:
            clauses.append("department_id = %s::uuid")
            params.append(str(department_id))
        if grievance_id is not None:
            clauses.append("grievance_id = %s::uuid")
            params.append(str(grievance_id))
        if run_id is not None:
            clauses.append("run_id = %s::uuid")
            params.append(str(run_id))
        if memory_id is not None:
            clauses.append("memory_id = %s::uuid")
            params.append(str(memory_id))
        where_sql = " AND ".join(clauses)
        safe_limit = max(1, min(int(limit), 100))
        safe_offset = max(0, int(offset))
        with open_backend_service_transaction(self._settings) as conn:
            rows = conn.execute(
                f"""
                SELECT id, source_department_code, grievance_id, memory_id, run_id,
                       pinned_epoch, action, actor_kind, safe_summary, source_refs,
                       status, created_at
                FROM app.agent_memory_receipts
                WHERE {where_sql}
                ORDER BY created_at DESC
                LIMIT %s OFFSET %s
                """,
                tuple([*params, safe_limit, safe_offset]),
            ).fetchall()
        return [
            {
                "id": str(r[0]),
                "department_code": str(r[1]),
                "grievance_id": str(r[2]) if r[2] else None,
                "memory_id": str(r[3]) if r[3] else None,
                "run_id": str(r[4]) if r[4] else None,
                "pinned_epoch": int(r[5]) if r[5] is not None else None,
                "action": str(r[6]),
                "actor_kind": str(r[7]),
                "safe_summary": str(r[8]),
                "source_refs": list(r[9]) if isinstance(r[9], list) else [],
                "status": str(r[10]),
                "created_at": r[11].isoformat() if r[11] else None,
            }
            for r in rows
        ]
