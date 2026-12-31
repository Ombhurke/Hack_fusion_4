"""Olostep as a source for the existing policy monitor: find official notices and read them.

It creates candidates for the human review that already exists. It never publishes, and it sends
only fixed search words and official URLs: no person, case or typed text can reach it.
API reference: https://docs.olostep.com/api-reference/scrapes/create and .../searches/create
"""

from __future__ import annotations

import asyncio
import hashlib
import io
from dataclasses import dataclass
from datetime import UTC, date, datetime
from typing import Any
from urllib.parse import urldefrag, urlparse

import httpx
from pypdf import PdfReader

from app.features.public_info.authority_ranking import sanitize_external_snippet
from app.features.public_info.policy_facts import MIN_READABLE_CHARS
from app.features.public_info.policy_monitor import (
    FetchedSourcePayload,
    PolicyFetcher,
    PolicyMonitorNotFoundError,
    PolicyMonitorService,
    normalize_policy_text,
)
from app.features.public_info.privacy_query_builder import (
    PrivacyBoundaryError,
    is_safe_public_url,
    scrub_text_for_public_query,
)
from app.features.public_info.schemas import PolicyDiscoveryResponse, PolicySourceRecord

BASE_URL = "https://api.olostep.com/v1"
SEARCH_CREDITS = 15
SCRAPE_CREDITS = 1
MAX_TRACKED_NOTICES = 100

_NOTICE_WORDS = {
    "state_gr": "government resolution",
    "municipal_notice": "public notice",
    "district_circular": "circular notification",
    "department_faq": "scheme guidelines",
}


class OlostepError(RuntimeError):
    """A provider failure with a message that is safe to show."""

    def __init__(self, code: str, message: str) -> None:
        super().__init__(message)
        self.code = code


@dataclass(frozen=True)
class FoundNotice:
    url: str
    title: str


@dataclass(frozen=True)
class ReadPage:
    status_code: int
    markdown: str


_FAILURES = {
    401: ("not_authorised", "Olostep rejected the API key."),
    402: ("no_credits", "The Olostep account has no credits left."),
    429: ("rate_limited", "Olostep is limiting requests. Try again later."),
}


class OlostepClient:
    """Two bounded calls. No retries, so one click can never multiply the cost."""

    def __init__(
        self,
        *,
        api_key: str,
        daily_credit_limit: int,
        timeout_seconds: float = 60.0,
        transport: httpx.AsyncBaseTransport | None = None,
        credit_store: Any | None = None,
    ) -> None:
        self._api_key = api_key
        self._timeout = timeout_seconds
        self._transport = transport
        self._credit_store = credit_store
        self.daily_credit_limit = daily_credit_limit
        self._spent = 0
        self._day: date | None = None
        self.lock = asyncio.Lock()

    @property
    def credits_used_today(self) -> int:
        today = datetime.now(UTC).date()
        if self._credit_store is not None and hasattr(self._credit_store, "get_credits_used"):
            return int(self._credit_store.get_credits_used(today.isoformat()))
        if self._day != today:
            self._day, self._spent = today, 0
        return self._spent

    def _reserve(self, expected: int) -> tuple[str, bool]:
        today_iso = datetime.now(UTC).date().isoformat()
        if self._credit_store is not None and hasattr(self._credit_store, "reserve_credits"):
            ok = bool(
                self._credit_store.reserve_credits(today_iso, expected, self.daily_credit_limit)
            )
            return today_iso, ok
        if self.credits_used_today + expected > self.daily_credit_limit:
            return today_iso, False
        self._spent += expected
        return today_iso, True

    def _adjust(self, day_iso: str, delta: int) -> None:
        if delta == 0:
            return
        if self._credit_store is not None and hasattr(self._credit_store, "adjust_credits"):
            self._credit_store.adjust_credits(day_iso, delta)
            return
        self._spent = max(0, self._spent + delta)

    async def _post(self, path: str, body: dict[str, Any], expected: int) -> dict[str, Any]:
        # Atomically reserve credits BEFORE sending the external paid request.
        day_iso, reserved = self._reserve(expected)
        if not reserved:
            raise OlostepError("budget_reached", "The daily Olostep credit limit is reached.")
        try:
            async with httpx.AsyncClient(
                timeout=self._timeout, transport=self._transport, follow_redirects=False
            ) as client:
                response = await client.post(
                    f"{BASE_URL}{path}",
                    json=body,
                    headers={"Authorization": f"Bearer {self._api_key}"},
                )
        except httpx.HTTPError as exc:
            # The request may have been charged, so keep the reserved credits counted.
            raise OlostepError("unreachable", "Olostep could not be reached.") from exc
        if response.status_code >= 400:
            # Refund confirmed 4xx rejections (401/402/429); keep 5xx conservatively counted.
            if 400 <= response.status_code < 500:
                self._adjust(day_iso, -expected)
            code, message = _FAILURES.get(
                response.status_code, ("provider_error", "Olostep could not complete the request.")
            )
            raise OlostepError(code, message)
        try:
            data = response.json()
        except ValueError as exc:
            raise OlostepError("bad_response", "Olostep sent an unreadable answer.") from exc
        used = data.get("credits_consumed") if isinstance(data, dict) else None
        if isinstance(used, int) and used >= 0 and used != expected:
            self._adjust(day_iso, used - expected)
        if not isinstance(data, dict) or not isinstance(data.get("result"), dict):
            raise OlostepError("bad_response", "Olostep sent an unexpected answer.")
        return dict(data["result"])

    async def search(self, query: str, *, host: str, limit: int) -> list[FoundNotice]:
        cache_key = hashlib.sha256(f"{host}|{limit}|{query}".encode()).hexdigest()
        if self._credit_store is not None and hasattr(self._credit_store, "get_cached_search"):
            cached = self._credit_store.get_cached_search(cache_key)
            if cached:
                import json as _json

                rows = _json.loads(cached)
                if isinstance(rows, list):
                    return [
                        FoundNotice(url=str(r["url"]), title=str(r["title"]))
                        for r in rows
                        if isinstance(r, dict) and r.get("url")
                    ]
        result = await self._post(
            "/searches",
            {
                "query": query,
                "limit": limit,
                "include_domains": [host],
                "zero_data_retention": True,
            },
            SEARCH_CREDITS,
        )
        links = result.get("links")
        notices = [
            FoundNotice(
                url=urldefrag(link["url"].strip()).url,
                title=sanitize_external_snippet(str(link.get("title") or ""), max_len=200),
            )
            for link in (links if isinstance(links, list) else [])
            if isinstance(link, dict) and isinstance(link.get("url"), str)
        ]
        if self._credit_store is not None and hasattr(self._credit_store, "put_cached_search"):
            import json as _json

            self._credit_store.put_cached_search(
                cache_key,
                query_text=query,
                host=host,
                response_json=_json.dumps([{"url": n.url, "title": n.title} for n in notices]),
            )
        return notices

    async def search_domains(
        self, query: str, *, hosts: list[str], limit: int = 4
    ) -> list[FoundNotice]:
        """Search across an allow-listed set of official domains with caching & credit guard."""
        clean_hosts = sorted({h.strip().lower() for h in hosts if h and h.strip()})
        if not clean_hosts:
            return []
        bounded_limit = max(1, min(limit, 8))
        host_key = ",".join(clean_hosts)
        cache_key = hashlib.sha256(f"multi|{host_key}|{bounded_limit}|{query}".encode()).hexdigest()
        if self._credit_store is not None and hasattr(self._credit_store, "get_cached_search"):
            cached = self._credit_store.get_cached_search(cache_key)
            if cached:
                import json as _json

                rows = _json.loads(cached)
                if isinstance(rows, list):
                    return [
                        FoundNotice(url=str(r["url"]), title=str(r["title"]))
                        for r in rows
                        if isinstance(r, dict) and r.get("url")
                    ]
        result = await self._post(
            "/searches",
            {
                "query": query,
                "limit": bounded_limit,
                "include_domains": clean_hosts,
                "zero_data_retention": True,
            },
            SEARCH_CREDITS,
        )
        links = result.get("links")
        notices = [
            FoundNotice(
                url=urldefrag(link["url"].strip()).url,
                title=sanitize_external_snippet(str(link.get("title") or ""), max_len=200),
            )
            for link in (links if isinstance(links, list) else [])
            if isinstance(link, dict) and isinstance(link.get("url"), str)
        ]
        if self._credit_store is not None and hasattr(self._credit_store, "put_cached_search"):
            import json as _json

            self._credit_store.put_cached_search(
                cache_key,
                query_text=query,
                host=clean_hosts[0],
                response_json=_json.dumps([{"url": n.url, "title": n.title} for n in notices]),
            )
        return notices

    async def read(self, url: str) -> ReadPage:
        result = await self._post(
            "/scrapes",
            {"url_to_scrape": url, "formats": ["markdown"], "country": "IN"},
            SCRAPE_CREDITS,
        )
        metadata = result.get("page_metadata")
        status = metadata.get("status_code") if isinstance(metadata, dict) else None
        text = result.get("markdown_content")
        return ReadPage(
            status_code=status if isinstance(status, int) else 200,
            markdown=text[:500_000] if isinstance(text, str) else "",
        )


class OlostepPolicyFetcher:
    """Read a page directly when that works, and through Olostep when it does not.

    The first method that works for a page is kept. The two return different text, so switching
    between them would look like a policy change.
    """

    def __init__(
        self, *, direct: PolicyFetcher, client: OlostepClient, allowed_hosts: tuple[str, ...]
    ) -> None:
        self._direct = direct
        self._client = client
        self._allowed_hosts = allowed_hosts

    async def fetch(
        self, source: PolicySourceRecord, *, timeout_seconds: float
    ) -> FetchedSourcePayload:
        # Registered portal pages keep their existing direct check. Only found notices may cost.
        if source.parent_source_id is None:
            return await self._direct.fetch(source, timeout_seconds=timeout_seconds)
        if source.fetched_via != "olostep":
            payload = _with_pdf_text(
                await self._direct.fetch(source, timeout_seconds=timeout_seconds)
            )
            readable = len(normalize_policy_text(payload.text_body)) >= MIN_READABLE_CHARS
            gone = payload.status_code in {404, 410}
            if source.fetched_via == "direct" or payload.not_modified or gone or readable:
                return payload
        if not is_safe_public_url(source.url, allowed_hosts=self._allowed_hosts):
            return FetchedSourcePayload(
                status_code=0, unreachable=True, error_note="The address is not an official one."
            )
        try:
            page = await self._client.read(source.url)
        except OlostepError as exc:
            return FetchedSourcePayload(status_code=0, unreachable=True, error_note=str(exc))
        if page.status_code >= 400 or not page.markdown.strip():
            return FetchedSourcePayload(
                status_code=page.status_code if page.status_code >= 400 else 0,
                unreachable=True,
                error_note="The page has no readable text.",
                fetched_via="olostep",
            )
        return FetchedSourcePayload(
            status_code=page.status_code,
            text_body=page.markdown,
            content_type="text/markdown",
            fetched_via="olostep",
        )


def _with_pdf_text(payload: FetchedSourcePayload) -> FetchedSourcePayload:
    if payload.unreachable or not payload.raw_bytes.startswith(b"%PDF"):
        return payload
    try:
        pages = PdfReader(io.BytesIO(payload.raw_bytes)).pages[:30]
        text = "\n".join(page.extract_text() or "" for page in pages)
    except Exception:
        text = ""
    return FetchedSourcePayload(
        status_code=payload.status_code,
        text_body=text[:500_000],
        raw_bytes=payload.raw_bytes,
        content_type="application/pdf",
        etag=payload.etag,
        last_modified=payload.last_modified,
    )


def build_query(source: PolicySourceRecord, now: datetime) -> str:
    """Words come only from the registered source, never from a person, a case or a request."""
    query = f"{source.name} {_NOTICE_WORDS[source.source_kind]} {now.year}"
    if scrub_text_for_public_query(query)[1]:
        raise PrivacyBoundaryError("The search text contains private information.")
    return query


async def discover_notices(
    monitor: PolicyMonitorService,
    client: OlostepClient,
    source_id: str,
    *,
    limit: int,
    now: datetime | None = None,
) -> PolicyDiscoveryResponse:
    """Find notices on one official site and put each new one through the normal review."""
    ts = now or datetime.now(UTC)
    repo = monitor.repo
    root = repo.get_source(source_id)
    if root is None or root.parent_source_id is not None:
        raise PolicyMonitorNotFoundError("Unknown policy source.")
    host = (urlparse(root.url).hostname or "").lower()
    query = build_query(root, ts)
    created: list[str] = []
    known = ignored = unreadable = 0
    async with client.lock:
        # One spare result, because the site's own start page is often first.
        found = await client.search(query, host=host, limit=limit + 1)
        for notice in found:
            target = (urlparse(notice.url).hostname or "").lower()
            official = target == host or target.endswith(f".{host}")
            if (
                not official
                or len(notice.url) > 1000
                or not is_safe_public_url(notice.url, allowed_hosts=monitor.allowed_hosts)
                or notice.url.rstrip("/") == root.url.rstrip("/")
            ):
                ignored += 1
                continue
            child_id = (
                f"{root.source_id[:48]}:{hashlib.sha256(notice.url.encode()).hexdigest()[:12]}"
            )
            if repo.get_source(child_id) is not None:
                known += 1
                continue
            tracked = sum(1 for s in repo.list_sources() if s.parent_source_id)
            if len(created) + unreadable >= limit or tracked >= MAX_TRACKED_NOTICES:
                ignored += 1
                continue
            repo.upsert_source(
                root.model_copy(
                    update={
                        "source_id": child_id,
                        "name": notice.title if len(notice.title) >= 2 else root.name,
                        "url": notice.url,
                        "parent_source_id": root.source_id,
                        "issuing_authority": root.name,
                        "last_etag": None,
                        "last_modified": None,
                        "last_content_hash": None,
                        "last_normalized_hash": None,
                        "last_checked_at": None,
                        "health_status": "healthy",
                        "failure_streak": 0,
                    }
                )
            )
            outcome = await monitor.poll_source(child_id, now=ts)
            if outcome.get("review_created"):
                created.append(str(outcome["review_id"]))
            else:
                # Forget a page that could not be read, so a later search can try it again.
                if hasattr(repo, "delete_source"):
                    repo.delete_source(child_id)
                else:
                    repo.sources.pop(child_id, None)
                unreadable += 1
    return PolicyDiscoveryResponse(
        source_id=root.source_id,
        query=query,
        found=len(found),
        created_review_ids=created,
        already_known=known,
        ignored=ignored,
        unreadable=unreadable,
        credits_used_today=client.credits_used_today,
        daily_credit_limit=client.daily_credit_limit,
    )
