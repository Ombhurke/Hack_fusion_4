"""Independent Policy Monitor & Human-Approved Knowledge Workflow (Modules 09-10)."""

from __future__ import annotations

import difflib
import hashlib
import logging
import re
import uuid
from dataclasses import dataclass
from datetime import UTC, datetime, timedelta
from typing import Any, Literal, Protocol

import httpx

from app.core.auth import AuthenticatedCitizen
from app.features.ai_support.config import AiSupportSettings, get_ai_support_settings
from app.features.public_info.authority_ranking import sanitize_external_snippet
from app.features.public_info.policy_facts import candidate_facts
from app.features.public_info.privacy_query_builder import (
    DEFAULT_ALLOWED_PUBLIC_HOSTS,
    is_safe_public_url,
)
from app.features.public_info.schemas import (
    NotificationQueueEntry,
    PolicyChangeKind,
    PolicyMonitorDecisionRequest,
    PolicyReviewItemRecord,
    PolicyRollbackRequest,
    PolicySourceRecord,
    PolicySubscriberPreferenceRequest,
    PublishedPolicyKnowledgeVersion,
)

logger = logging.getLogger("loksuno.public_info.policy_monitor")


class PolicyMonitorConflictError(RuntimeError):
    """Raised when optimistic version concurrency lock detects a stale review decision."""


class PolicyMonitorNotFoundError(KeyError):
    """Raised when requested source or review item does not exist."""


class PolicyMonitorPermissionError(PermissionError):
    """Raised when an unauthorized caller attempts a reviewer operation."""


class PolicyMonitorStateError(ValueError):
    """Raised when requested workflow transition is invalid."""


@dataclass(frozen=True)
class FetchedSourcePayload:
    """Result from bounded HTTP conditional poll of an official policy URL."""

    status_code: int
    text_body: str = ""
    raw_bytes: bytes = b""
    content_type: str = "text/html"
    etag: str | None = None
    last_modified: str | None = None
    not_modified: bool = False
    unreachable: bool = False
    error_note: str | None = None
    fetched_via: Literal["direct", "olostep"] = "direct"


class PolicyFetcher(Protocol):
    """Fetcher interface allowing deterministic fakes alongside httpx."""

    async def fetch(
        self, source: PolicySourceRecord, *, timeout_seconds: float
    ) -> FetchedSourcePayload: ...


class HttpxPolicyFetcher:
    """Bounded HTTPS conditional fetcher with SSRF/host verification."""

    def __init__(self, *, allowed_hosts: tuple[str, ...] = DEFAULT_ALLOWED_PUBLIC_HOSTS) -> None:
        self._allowed_hosts = allowed_hosts

    async def fetch(
        self,
        source: PolicySourceRecord,
        *,
        timeout_seconds: float,
    ) -> FetchedSourcePayload:
        if not is_safe_public_url(source.url, allowed_hosts=self._allowed_hosts):
            return FetchedSourcePayload(
                status_code=0,
                unreachable=True,
                error_note="Source URL blocked by HTTPS/allowlist safety policy.",
            )
        headers: dict[str, str] = {"User-Agent": "LokSuno-PolicyMonitor/1.0"}
        if source.last_etag:
            headers["If-None-Match"] = source.last_etag
        if source.last_modified:
            headers["If-Modified-Since"] = source.last_modified
        try:
            async with httpx.AsyncClient(
                timeout=timeout_seconds,
                follow_redirects=False,
            ) as client:
                resp = await client.get(source.url, headers=headers)
        except httpx.HTTPError as exc:
            return FetchedSourcePayload(
                status_code=0,
                unreachable=True,
                error_note=f"Fetch error: {type(exc).__name__}",
            )

        if resp.status_code == 304:
            return FetchedSourcePayload(
                status_code=304,
                not_modified=True,
                etag=resp.headers.get("ETag") or source.last_etag,
                last_modified=resp.headers.get("Last-Modified") or source.last_modified,
            )
        if resp.status_code >= 400:
            # Missing page / HTTP 404/410/5xx must NOT trigger silent revocation
            return FetchedSourcePayload(
                status_code=resp.status_code,
                unreachable=True,
                error_note=f"HTTP {resp.status_code} while checking source",
            )
        body_bytes = resp.content[:2_000_000]
        return FetchedSourcePayload(
            status_code=resp.status_code,
            text_body=resp.text[:500_000],
            raw_bytes=body_bytes,
            content_type=resp.headers.get("content-type", "text/plain"),
            etag=resp.headers.get("ETag"),
            last_modified=resp.headers.get("Last-Modified"),
        )


class FakePolicyFetcher:
    """Deterministic fetcher double for automated tests & offline smoke runs."""

    def __init__(self) -> None:
        self._payloads: dict[str, FetchedSourcePayload] = {}
        self.requested_headers_log: list[tuple[str, str | None, str | None]] = []

    def set_payload(self, source_id: str, payload: FetchedSourcePayload) -> None:
        self._payloads[source_id] = payload

    async def fetch(
        self,
        source: PolicySourceRecord,
        *,
        timeout_seconds: float,
    ) -> FetchedSourcePayload:
        self.requested_headers_log.append(
            (source.source_id, source.last_etag, source.last_modified)
        )
        return self._payloads.get(
            source.source_id,
            FetchedSourcePayload(
                status_code=304,
                not_modified=True,
                etag=source.last_etag,
                last_modified=source.last_modified,
            ),
        )


# Default Maharashtra & Nanded authoritative registry (verified HTTPS gov domains)
def default_policy_sources() -> list[PolicySourceRecord]:
    return [
        PolicySourceRecord(
            source_id="mh-gr-portal",
            name="Government of Maharashtra Resolutions Portal",
            jurisdiction="Maharashtra",
            authority_tier=1,
            source_kind="state_gr",
            url="https://gr.maharashtra.gov.in/1145/Government-Resolutions",
            department_code="GENERAL_ADMIN",
            poll_interval_minutes=60,
        ),
        PolicySourceRecord(
            source_id="mh-ladki-bahin",
            name="Mukhyamantri Majhi Ladki Bahin Yojana Official Portal",
            jurisdiction="Maharashtra",
            authority_tier=1,
            source_kind="department_faq",
            url="https://ladakibahin.maharashtra.gov.in/",
            department_code="WOMEN_CHILD",
            poll_interval_minutes=120,
        ),
        PolicySourceRecord(
            source_id="nanded-district-notices",
            name="Nanded District Administration Official Notices",
            jurisdiction="Nanded, Maharashtra",
            authority_tier=2,
            source_kind="district_circular",
            url="https://nanded.gov.in/en/notice_category/announcements/",
            department_code="REVENUE",
            poll_interval_minutes=60,
        ),
        PolicySourceRecord(
            source_id="nanded-nwcmc-notices",
            name="Nanded Waghala City Municipal Corporation Notices",
            jurisdiction="Nanded, Maharashtra",
            authority_tier=2,
            source_kind="municipal_notice",
            url="https://nandedwaghalacorporation.in/",
            department_code="WATER_SUPPLY",
            poll_interval_minutes=60,
        ),
    ]


_BOILERPLATE_LINE_RE = re.compile(
    r"(?i)^(?:page\s+\d+\s+of\s+\d+|last\s+updated\s*:.*|copyright\s*©.*|"
    r"menu|skip\s+to\s+main\s+content|screen\s+reader\s+access|visitor\s+count.*)$"
)
_PDF_URL_RE = re.compile(r"https://[^\s\"'<>]+\.pdf\b", re.IGNORECASE)


def normalize_policy_text(raw_text: str) -> str:
    """Normalize policy HTML/text so formatting/timestamp/header jitter does not trigger diffs."""
    without_tags = re.sub(r"<[^>]+>", "\n", raw_text)
    normalized_lines: list[str] = []
    for raw_line in without_tags.splitlines():
        line = sanitize_external_snippet(raw_line, max_len=600)
        line = re.sub(r"\s+", " ", line).strip()
        if not line or len(line) < 3:
            continue
        if _BOILERPLATE_LINE_RE.match(line):
            continue
        normalized_lines.append(line)
    return "\n".join(normalized_lines)


def detect_low_confidence_ocr(text_body: str, content_type: str) -> tuple[bool, str | None]:
    """Flag scanned PDFs or low-extractability documents for manual human inspection."""
    normalized = normalize_policy_text(text_body)
    is_pdf = "pdf" in content_type.lower() or text_body.lstrip().startswith("%PDF")
    if is_pdf and len(normalized) < 80:
        return (
            True,
            "PDF appears to be a scanned image with insufficient extractable text "
            "(OCR check required).",
        )
    if "[ocr_low_confidence]" in text_body.lower() or "scanned copy" in normalized.lower():
        return True, "Source flagged as scanned document / low-confidence OCR; verify original PDF."
    return False, None


def extract_replacement_pdf_url(text_body: str, allowed_hosts: tuple[str, ...]) -> str | None:
    """Extract first verified safe PDF URL mentioned in notice body if present."""
    for match in _PDF_URL_RE.findall(text_body):
        if is_safe_public_url(match, allowed_hosts=allowed_hosts):
            return match
    return None


def compute_policy_diff(previous_text: str, new_text: str) -> tuple[str, list[str], list[str]]:
    """Compute concise added/removed summary from normalized policy text."""
    prev_lines = previous_text.splitlines() if previous_text else []
    new_lines = new_text.splitlines() if new_text else []
    added: list[str] = []
    removed: list[str] = []
    for line in difflib.unified_diff(prev_lines, new_lines, lineterm="", n=0):
        if line.startswith(("---", "+++", "@@")):
            continue
        if line.startswith("+"):
            added.append(line[1:].strip()[:240])
        elif line.startswith("-"):
            removed.append(line[1:].strip()[:240])
    summary = (
        f"+{len(added)} added / -{len(removed)} removed normalized lines"
        if (added or removed)
        else "Replacement document or structural change detected"
    )
    return summary, added[:20], removed[:20]


class InMemoryPolicyMonitorRepository:
    """In-memory store supporting deduplication, optimistic locking, rollback, and notifications."""

    def __init__(self, *, initial_sources: list[PolicySourceRecord] | None = None) -> None:
        self.sources: dict[str, PolicySourceRecord] = {
            s.source_id: s for s in (initial_sources or default_policy_sources())
        }
        self.normalized_snapshots: dict[str, str] = {}
        self.previous_pdf_urls: dict[str, str | None] = {}
        self.reviews: dict[str, PolicyReviewItemRecord] = {}
        self.dedup_index: dict[tuple[str, str], str] = {}
        self.published_versions: list[PublishedPolicyKnowledgeVersion] = []
        self.notifications: list[NotificationQueueEntry] = []
        self.notification_keys: set[tuple[str, int, str, str]] = set()
        self.subscribers: dict[str, dict[str, Any]] = {}
        self.authorized_officer_ids: list[str] = ["officer-policy-lead"]
        # Seeded aggregate grievance counts per department (anonymized count only — zero PII)
        self.department_active_grievance_counts: dict[str, int] = {
            "WATER_SUPPLY": 14,
            "REVENUE": 9,
            "WOMEN_CHILD": 6,
            "GENERAL_ADMIN": 4,
            "ROADS": 11,
        }

    def list_sources(self) -> list[PolicySourceRecord]:
        return list(self.sources.values())

    def get_source(self, source_id: str) -> PolicySourceRecord | None:
        return self.sources.get(source_id)

    def upsert_source(self, source: PolicySourceRecord) -> PolicySourceRecord:
        self.sources[source.source_id] = source
        return source

    def list_reviews(self, *, status: str | None = None) -> list[PolicyReviewItemRecord]:
        items = list(self.reviews.values())
        if status:
            items = [item for item in items if item.status == status]
        items.sort(key=lambda r: r.detected_at, reverse=True)
        return items

    def get_review(self, review_id: str) -> PolicyReviewItemRecord | None:
        return self.reviews.get(review_id)

    def find_by_dedup_key(
        self, source_id: str, normalized_hash: str
    ) -> PolicyReviewItemRecord | None:
        rid = self.dedup_index.get((source_id, normalized_hash))
        return self.reviews.get(rid) if rid else None

    def save_review(self, item: PolicyReviewItemRecord) -> PolicyReviewItemRecord:
        self.reviews[item.review_id] = item
        self.dedup_index[(item.source_id, item.normalized_hash)] = item.review_id
        return item

    def get_affected_grievance_count(self, department_codes: list[str]) -> int:
        return sum(
            self.department_active_grievance_counts.get(code, 0) for code in department_codes
        )

    def list_published_versions(self) -> list[PublishedPolicyKnowledgeVersion]:
        return sorted(self.published_versions, key=lambda v: v.knowledge_version, reverse=True)

    def get_active_knowledge_for_source(
        self, source_id: str
    ) -> PublishedPolicyKnowledgeVersion | None:
        active = [v for v in self.published_versions if v.source_id == source_id and v.active]
        return (
            sorted(active, key=lambda v: v.knowledge_version, reverse=True)[0] if active else None
        )

    def list_notifications(self) -> list[NotificationQueueEntry]:
        return list(self.notifications)


def _is_authorized_reviewer(
    actor: AuthenticatedCitizen,
    settings: AiSupportSettings,
) -> bool:
    """Enforce reviewer RBAC (explicit allowlist, bootstrap admin, or DB admin)."""
    allowed_ids = {
        uid.strip() for uid in settings.public_info_reviewer_user_ids.split(",") if uid.strip()
    }
    if str(actor.user_id) in allowed_ids:
        return True
    try:
        from app.core.config import get_settings
        from app.core.database import open_backend_service_transaction

        core_cfg = get_settings()
        if (
            core_cfg.bootstrap_admin_email
            and actor.email
            and actor.email.strip().lower() == core_cfg.bootstrap_admin_email.strip().lower()
        ):
            return True
        if core_cfg.database_url:
            with open_backend_service_transaction(core_cfg) as conn:
                admin_row = conn.execute(
                    "SELECT 1 FROM app.platform_admins WHERE user_id = %s AND is_active = true",
                    (actor.user_id,),
                ).fetchone()
                if admin_row is not None:
                    return True
                staff_row = conn.execute(
                    """
                    SELECT 1 FROM app.staff_assignments
                    WHERE user_id = %s AND is_active = true AND role = 'admin'
                    """,
                    (actor.user_id,),
                ).fetchone()
                if staff_row is not None:
                    return True
    except Exception:
        pass
    return False


class PolicyMonitorService:
    """Monitors official portals, builds change reviews, and runs human-approved publication."""

    def __init__(
        self,
        *,
        repo: InMemoryPolicyMonitorRepository | None = None,
        fetcher: PolicyFetcher | None = None,
        settings: AiSupportSettings | None = None,
    ) -> None:
        self._settings = settings or get_ai_support_settings()
        self._repo = repo or InMemoryPolicyMonitorRepository()
        allowed_hosts = (
            tuple(
                h.strip().lower()
                for h in self._settings.public_info_allowed_hosts.split(",")
                if h.strip()
            )
            or DEFAULT_ALLOWED_PUBLIC_HOSTS
        )
        self._allowed_hosts = allowed_hosts
        self._fetcher: PolicyFetcher = fetcher or HttpxPolicyFetcher(allowed_hosts=allowed_hosts)

    @property
    def repo(self) -> InMemoryPolicyMonitorRepository:
        return self._repo

    @property
    def allowed_hosts(self) -> tuple[str, ...]:
        return self._allowed_hosts

    def _candidate_block(self, review: PolicyReviewItemRecord) -> str | None:
        """Why a notice found on the web may not be published, or None."""
        if review.facts is None:
            return None
        if self._settings.policy_lab_dataset_authoritative:
            return (
                "The lab dataset is the authoritative policy. A notice from the web cannot be "
                "published while that setting is on."
            )
        if review.facts.blocking_issues:
            return " ".join(review.facts.blocking_issues)
        return None

    def _as_candidate(
        self,
        review: PolicyReviewItemRecord,
        source: PolicySourceRecord,
        *,
        raw_text: str,
        normalized_text: str,
        change_kind: PolicyChangeKind,
        now: datetime,
    ) -> PolicyReviewItemRecord:
        facts = candidate_facts(
            source,
            raw_text=raw_text,
            normalized_text=normalized_text,
            document_hash=review.content_hash,
            change_kind=change_kind,
            low_ocr=review.low_confidence_ocr,
            now=now,
        )
        lines = [f"### {facts.title}", f"- Issued by: {facts.issuing_authority}"]
        lines.append(f"- Source: {source.url}")
        if facts.publication_date:
            lines.append(f"- Published: {facts.publication_date.isoformat()}")
        if facts.effective_date:
            lines.append(f"- Effective: {facts.effective_date.isoformat()}")
        body = (
            "The source no longer offers this notice."
            if change_kind == "withdrawn"
            else facts.extract
        )
        return review.model_copy(
            update={
                "title": facts.title,
                "facts": facts,
                "proposed_knowledge_markdown": "\n".join([*lines, "", body]),
                # No per-notice case count exists, so none is shown.
                "affected_active_grievance_count": 0,
                "impact_summary": "The number of affected cases was not calculated.",
            }
        )

    def _withdrawn_review(
        self, source: PolicySourceRecord, *, now: datetime
    ) -> PolicyReviewItemRecord | None:
        """Ask a person about a notice that was missing twice. It is never revoked by itself."""
        marker = f"withdrawn:{source.last_normalized_hash}"
        if self._repo.find_by_dedup_key(source.source_id, marker) is not None:
            return None
        known_text = self._repo.normalized_snapshots.get(source.source_id, "")
        review = PolicyReviewItemRecord(
            review_id=str(uuid.uuid4()),
            source_id=source.source_id,
            source_name=source.name,
            jurisdiction=source.jurisdiction,
            title=source.name,
            source_url=source.url,
            content_hash=source.last_content_hash or "",
            normalized_hash=marker,
            diff_summary="The notice is no longer at its official address",
            affected_department_codes=[source.department_code] if source.department_code else [],
            detected_at=now,
        )
        return self._repo.save_review(
            self._as_candidate(
                review,
                source,
                raw_text="",
                normalized_text=known_text,
                change_kind="withdrawn",
                now=now,
            )
        )

    def register_subscriber_preference(
        self,
        *,
        subscriber_id: str,
        pref: PolicySubscriberPreferenceRequest,
    ) -> dict[str, Any]:
        record = {
            "subscriber_id": subscriber_id,
            "opt_in": pref.opt_in,
            "jurisdiction": pref.jurisdiction,
            "topics": list(pref.topics),
            "updated_at": datetime.now(UTC).isoformat(),
        }
        self._repo.subscribers[subscriber_id] = record
        return record

    async def poll_source(
        self,
        source_id: str,
        *,
        now: datetime | None = None,
        force: bool = False,
    ) -> dict[str, Any]:
        """Poll a registered official source safely; respect flag, conditional fetch, and dedup."""
        if not self._settings.policy_monitoring_enabled and not force:
            return {"status": "disabled_by_flag", "source_id": source_id, "review_created": False}

        source = self._repo.get_source(source_id)
        if source is None:
            raise PolicyMonitorNotFoundError(f"Unknown policy source: {source_id}")

        ts = now or datetime.now(UTC)
        payload = await self._fetcher.fetch(
            source, timeout_seconds=float(self._settings.public_info_timeout_seconds)
        )

        if payload.unreachable:
            updated = source.model_copy(
                update={
                    "last_checked_at": ts,
                    "health_status": "source_unreachable",
                    "failure_streak": source.failure_streak + 1,
                }
            )
            self._repo.upsert_source(updated)
            if (
                source.parent_source_id
                and source.last_normalized_hash
                and payload.status_code in {404, 410}
                and updated.failure_streak >= 2
            ):
                withdrawn = self._withdrawn_review(updated, now=ts)
                if withdrawn is not None:
                    return {
                        "status": "review_created",
                        "source_id": source_id,
                        "review_created": True,
                        "review_id": withdrawn.review_id,
                    }
            # Missing page / outage must NOT revoke active policy or reject active reviews!
            return {
                "status": "source_unreachable",
                "source_id": source_id,
                "review_created": False,
                "error_note": payload.error_note,
            }

        if payload.not_modified:
            updated = source.model_copy(
                update={
                    "last_checked_at": ts,
                    "last_etag": payload.etag or source.last_etag,
                    "last_modified": payload.last_modified or source.last_modified,
                    "health_status": "healthy",
                    "failure_streak": 0,
                }
            )
            self._repo.upsert_source(updated)
            return {"status": "not_modified", "source_id": source_id, "review_created": False}

        raw_hash = hashlib.sha256(
            payload.raw_bytes or payload.text_body.encode("utf-8", errors="ignore")
        ).hexdigest()
        normalized_text = normalize_policy_text(payload.text_body)
        replacement_pdf = extract_replacement_pdf_url(payload.text_body, self._allowed_hosts)
        prev_pdf = self._repo.previous_pdf_urls.get(source_id)
        pdf_changed = bool(replacement_pdf and replacement_pdf != prev_pdf)

        norm_seed = f"{normalized_text}\n__PDF__:{replacement_pdf or ''}"
        norm_hash = hashlib.sha256(norm_seed.encode("utf-8")).hexdigest()
        low_ocr, ocr_note = detect_low_confidence_ocr(payload.text_body, payload.content_type)

        updated_source = source.model_copy(
            update={
                "last_checked_at": ts,
                "last_etag": payload.etag,
                "last_modified": payload.last_modified,
                "last_content_hash": raw_hash,
                "last_normalized_hash": norm_hash,
                "health_status": "low_confidence_ocr" if low_ocr else "healthy",
                "failure_streak": 0,
                "fetched_via": payload.fetched_via,
            }
        )
        self._repo.upsert_source(updated_source)

        # Deduplicate unchanged normalized content & unchanged PDF target
        if source.last_normalized_hash == norm_hash and not pdf_changed:
            return {
                "status": "unchanged_normalized",
                "source_id": source_id,
                "review_created": False,
            }

        existing = self._repo.find_by_dedup_key(source_id, norm_hash)
        if existing is not None:
            return {
                "status": "deduplicated",
                "source_id": source_id,
                "review_created": False,
                "review_id": existing.review_id,
            }

        prev_norm = self._repo.normalized_snapshots.get(source_id, "")
        diff_summary, added, removed = compute_policy_diff(prev_norm, normalized_text)
        if pdf_changed and replacement_pdf:
            diff_summary = f"{diff_summary}; replacement PDF detected: {replacement_pdf}"

        self._repo.normalized_snapshots[source_id] = normalized_text
        self._repo.previous_pdf_urls[source_id] = replacement_pdf

        # Supersede any still-pending earlier review for the same source
        for prev_review in self._repo.list_reviews(status="pending"):
            if prev_review.source_id == source_id:
                self._repo.save_review(
                    prev_review.model_copy(
                        update={
                            "status": "superseded",
                            "version": prev_review.version + 1,
                        }
                    )
                )

        dept_codes = [source.department_code] if source.department_code else ["GENERAL_ADMIN"]
        affected_count = self._repo.get_affected_grievance_count(dept_codes)
        impact_summary = (
            f"Affects {affected_count} active anonymized grievance(s) across "
            f"{', '.join(dept_codes)} (aggregate count only; no citizen identities exposed)."
        )
        proposed_md = (
            f"### {source.name} ({source.jurisdiction})\n"
            f"- Source: {source.url}\n"
            + (f"- PDF Notice: {replacement_pdf}\n" if replacement_pdf else "")
            + "\n"
            + "\n".join(added[:12] or [normalized_text[:800]])
        )

        review = PolicyReviewItemRecord(
            review_id=str(uuid.uuid4()),
            source_id=source.source_id,
            source_name=source.name,
            jurisdiction=source.jurisdiction,
            title=f"Policy update detected: {source.name}",
            source_url=source.url,
            replacement_pdf_url=replacement_pdf,
            status="pending",
            publish_state="unpublished",
            version=1,
            content_hash=raw_hash,
            normalized_hash=norm_hash,
            diff_summary=diff_summary,
            added_lines=added,
            removed_lines=removed,
            low_confidence_ocr=low_ocr,
            ocr_confidence_note=ocr_note,
            affected_department_codes=dept_codes,
            affected_active_grievance_count=affected_count,
            impact_summary=impact_summary,
            proposed_knowledge_markdown=proposed_md,
            detected_at=ts,
        )
        if source.parent_source_id:
            review = self._as_candidate(
                review,
                updated_source,
                raw_text=payload.text_body,
                normalized_text=normalized_text,
                change_kind="updated" if prev_norm else "new",
                now=ts,
            )
        self._repo.save_review(review)
        logger.info(
            "policy_monitor.review_created source=%s review_id=%s", source_id, review.review_id
        )
        return {
            "status": "review_created",
            "source_id": source_id,
            "review_created": True,
            "review_id": review.review_id,
        }

    async def poll_all_enabled(
        self, *, now: datetime | None = None, force: bool = False, only_due: bool = False
    ) -> list[dict[str, Any]]:
        """`only_due` skips a source until its own poll interval has passed."""
        ts = now or datetime.now(UTC)
        results: list[dict[str, Any]] = []
        for source in self._repo.list_sources():
            if not source.enabled:
                continue
            wait = timedelta(minutes=source.poll_interval_minutes)
            if only_due and source.last_checked_at and ts - source.last_checked_at < wait:
                continue
            res = await self.poll_source(source.source_id, now=now, force=force)
            results.append(res)
        return results

    def decide_review(
        self,
        *,
        review_id: str,
        request: PolicyMonitorDecisionRequest,
        reviewer: AuthenticatedCitizen,
        now: datetime | None = None,
    ) -> PolicyReviewItemRecord:
        if not _is_authorized_reviewer(reviewer, self._settings):
            raise PolicyMonitorPermissionError("Authorized policy reviewer permission required.")

        review = self._repo.get_review(review_id)
        if review is None:
            raise PolicyMonitorNotFoundError(f"Review item {review_id} not found.")

        if review.version != request.expected_version:
            raise PolicyMonitorConflictError(
                f"Stale review version: expected {request.expected_version}, "
                f"current {review.version}."
            )
        if review.status not in {"draft", "pending"}:
            raise PolicyMonitorConflictError(
                f"Review item is already in terminal/decided state '{review.status}'."
            )

        ts = now or datetime.now(UTC)
        reviewer_id = str(reviewer.user_id)

        if request.decision == "rejected":
            updated = review.model_copy(
                update={
                    "status": "rejected",
                    "publish_state": "unpublished",
                    "version": review.version + 1,
                    "decided_at": ts,
                    "decided_by_user_id": reviewer_id,
                    "decision_note": request.decision_note,
                }
            )
            return self._repo.save_review(updated)

        # Approval branch (Module 10)
        if not self._settings.policy_publication_enabled:
            # Flag protects production knowledge mutation while allowing explicit test overrides
            raise PolicyMonitorStateError(
                "Policy publication is currently disabled (policy_publication_enabled=false)."
            )

        blocked = self._candidate_block(review)
        if blocked:
            raise PolicyMonitorStateError(blocked)

        effective_at = request.effective_at or ts
        if effective_at.tzinfo is None:
            effective_at = effective_at.replace(tzinfo=UTC)

        is_future_effective = effective_at > ts
        if is_future_effective:
            updated = review.model_copy(
                update={
                    "status": "approved",
                    "publish_state": "scheduled",
                    "version": review.version + 1,
                    "effective_at": effective_at,
                    "decided_at": ts,
                    "decided_by_user_id": reviewer_id,
                    "decision_note": request.decision_note,
                }
            )
            return self._repo.save_review(updated)

        return self._publish_review_version(
            review=review.model_copy(
                update={
                    "status": "approved",
                    "version": review.version + 1,
                    "effective_at": effective_at,
                    "decided_at": ts,
                    "decided_by_user_id": reviewer_id,
                    "decision_note": request.decision_note,
                }
            ),
            publisher_id=reviewer_id,
            now=ts,
        )

    def publish_due_scheduled(self, *, now: datetime | None = None) -> list[PolicyReviewItemRecord]:
        """Publish any approved+scheduled policy updates whose effective_at <= now."""
        if not self._settings.policy_publication_enabled:
            return []
        ts = now or datetime.now(UTC)
        published_now: list[PolicyReviewItemRecord] = []
        for item in self._repo.list_reviews(status="approved"):
            if item.publish_state != "scheduled":
                continue
            eff = item.effective_at or ts
            if eff <= ts and self._candidate_block(item) is None:
                published_item = self._publish_review_version(
                    review=item.model_copy(update={"version": item.version + 1}),
                    publisher_id=item.decided_by_user_id or "scheduler",
                    now=ts,
                )
                published_now.append(published_item)
        return published_now

    def _publish_review_version(
        self,
        *,
        review: PolicyReviewItemRecord,
        publisher_id: str,
        now: datetime,
    ) -> PolicyReviewItemRecord:
        next_ver = max((v.knowledge_version for v in self._repo.published_versions), default=0) + 1
        # Deactivate previous active versions for same source cleanly
        for idx, existing_ver in enumerate(self._repo.published_versions):
            if existing_ver.source_id == review.source_id and existing_ver.active:
                self._repo.published_versions[idx] = existing_ver.model_copy(
                    update={"active": False, "superseded_by_version": next_ver}
                )

        published_entry = PublishedPolicyKnowledgeVersion(
            knowledge_version=next_ver,
            review_id=review.review_id,
            source_id=review.source_id,
            title=review.title,
            jurisdiction=review.jurisdiction,
            department_codes=review.affected_department_codes,
            content_markdown=review.proposed_knowledge_markdown,
            source_url=review.replacement_pdf_url or review.source_url,
            published_at=now,
            effective_at=review.effective_at or now,
            published_by_user_id=publisher_id,
            active=True,
        )
        self._repo.published_versions.append(published_entry)

        self._queue_notifications_once(
            review=review,
            knowledge_version=next_ver,
            now=now,
        )

        updated_review = review.model_copy(
            update={
                "publish_state": "published",
                "published_knowledge_version": next_ver,
                "notifications_queued_for_version": next_ver,
            }
        )
        return self._repo.save_review(updated_review)

    def _queue_notifications_once(
        self,
        *,
        review: PolicyReviewItemRecord,
        knowledge_version: int,
        now: datetime,
    ) -> int:
        queued = 0
        notif_status: Literal["queued", "suppressed_by_flag"] = (
            "queued" if self._settings.policy_notifications_enabled else "suppressed_by_flag"
        )
        recipients: list[tuple[Literal["authorized_officer", "opt_in_subscriber"], str]] = [
            ("authorized_officer", officer_id) for officer_id in self._repo.authorized_officer_ids
        ]
        for sub_id, pref in self._repo.subscribers.items():
            if pref.get("opt_in"):
                recipients.append(("opt_in_subscriber", sub_id))

        for r_kind, r_id in recipients:
            dedup_key = (review.review_id, knowledge_version, r_kind, r_id)
            if dedup_key in self._repo.notification_keys:
                continue
            self._repo.notification_keys.add(dedup_key)
            self._repo.notifications.append(
                NotificationQueueEntry(
                    notification_id=str(uuid.uuid4()),
                    review_id=review.review_id,
                    knowledge_version=knowledge_version,
                    recipient_kind=r_kind,
                    recipient_id=r_id,
                    channel="in_app",
                    title=f"Approved policy update v{knowledge_version}: {review.source_name}",
                    summary=review.impact_summary or review.diff_summary,
                    created_at=now,
                    status=notif_status,
                )
            )
            queued += 1
        return queued

    def rollback(
        self,
        *,
        review_id: str,
        request: PolicyRollbackRequest,
        reviewer: AuthenticatedCitizen,
        now: datetime | None = None,
    ) -> dict[str, Any]:
        if not _is_authorized_reviewer(reviewer, self._settings):
            raise PolicyMonitorPermissionError("Authorized policy reviewer permission required.")
        review = self._repo.get_review(review_id)
        if review is None:
            raise PolicyMonitorNotFoundError(f"Review item {review_id} not found.")
        if review.publish_state != "published" or review.published_knowledge_version is None:
            raise PolicyMonitorStateError("Only a published policy update can be rolled back.")

        source_versions = sorted(
            [v for v in self._repo.published_versions if v.source_id == review.source_id],
            key=lambda v: v.knowledge_version,
        )
        prior_candidates = [
            v for v in source_versions if v.knowledge_version < review.published_knowledge_version
        ]
        target_ver = None
        if request.target_knowledge_version is not None:
            for v in prior_candidates:
                if v.knowledge_version == request.target_knowledge_version:
                    target_ver = v
                    break
        elif prior_candidates:
            target_ver = prior_candidates[-1]

        # Deactivate rolled-back version & re-activate previous version if one exists
        for idx, ver in enumerate(self._repo.published_versions):
            if ver.source_id != review.source_id:
                continue
            if ver.knowledge_version == review.published_knowledge_version:
                self._repo.published_versions[idx] = ver.model_copy(update={"active": False})
            elif target_ver is not None and ver.knowledge_version == target_ver.knowledge_version:
                self._repo.published_versions[idx] = ver.model_copy(
                    update={"active": True, "superseded_by_version": None}
                )

        ts = now or datetime.now(UTC)
        updated_review = review.model_copy(
            update={
                "publish_state": "rolled_back",
                "version": review.version + 1,
                "decided_at": ts,
                "decided_by_user_id": str(reviewer.user_id),
                "decision_note": f"Rollback: {request.reason}",
            }
        )
        self._repo.save_review(updated_review)
        return {
            "rolled_back_review_id": review.review_id,
            "rolled_back_version": review.published_knowledge_version,
            "restored_version": target_ver.knowledge_version if target_ver else None,
        }
