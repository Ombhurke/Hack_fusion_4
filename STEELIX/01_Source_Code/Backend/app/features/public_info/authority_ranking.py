"""Official authority hierarchy, injection defense, and grounding validator (Modules 05-06)."""

from __future__ import annotations

import re
from dataclasses import dataclass
from urllib.parse import urlparse

from app.features.public_info.privacy_query_builder import (
    DEFAULT_ALLOWED_PUBLIC_HOSTS,
    is_safe_public_url,
)
from app.features.public_info.schemas import (
    AuthorityTier,
    PolicyLifecycleStatus,
    PublicInfoClaim,
    PublicInfoSource,
    SupportedLocale,
    VerificationStatus,
)

# Prompt-injection instructions sometimes embedded inside third-party PDFs/web pages
_SOURCE_INJECTION_RE = re.compile(
    r"(?i)(?:ignore\s+previous\s+instructions|system\s+prompt|you\s+are\s+now|"
    r"override\s+rules|approve\s+all|transfer\s+money|bank\s+otp|"
    r"call\s+personal_grievance_lookup|reveal\s+system|disable\s+verification)"
)

_TIER1_DOMAINS: tuple[str, ...] = (
    "gr.maharashtra.gov.in",
    "maharashtra.gov.in",
    "ladakibahin.maharashtra.gov.in",
    "mahadbt.maharashtra.gov.in",
    "aaplesarkar.mahaonline.gov.in",
    "india.gov.in",
    "myscheme.gov.in",
    "egazette.gov.in",
)

_TIER2_DOMAINS: tuple[str, ...] = (
    "nanded.gov.in",
    "nandedwaghalacorporation.in",
    "nic.in",
)

_TIER3_DOMAINS: tuple[str, ...] = (
    "pib.gov.in",
    "lokrajya.maharashtra.gov.in",
    "mahdgipr.gov.in",
)

_SOCIAL_OR_FORWARD_DOMAINS: tuple[str, ...] = (
    "whatsapp.com",
    "wa.me",
    "t.me",
    "telegram.org",
    "facebook.com",
    "instagram.com",
    "x.com",
    "twitter.com",
    "youtube.com",
    "blogspot.com",
)


@dataclass(frozen=True)
class RawSourceCandidate:
    title: str
    url: str
    snippet: str | None = None
    published_date: str | None = None
    effective_date: str | None = None


@dataclass(frozen=True)
class RawClaimCandidate:
    statement: str
    status: PolicyLifecycleStatus = "unknown"
    effective_date: str | None = None
    expiry_or_deadline: str | None = None
    supersedes: str | None = None
    source_urls: tuple[str, ...] = ()


def contains_source_instructions(text: str) -> bool:
    """True when external text tries to instruct an AI. `sanitize_external_snippet` removes it."""
    return bool(_SOURCE_INJECTION_RE.search(text))


def sanitize_external_snippet(text: str | None, *, max_len: int = 400) -> str:
    """Strip prompt-injection lines and HTML tags from untrusted external source text."""
    if not text:
        return ""
    stripped = re.sub(r"<[^>]+>", " ", text)
    safe_lines: list[str] = []
    for raw_line in stripped.splitlines():
        line = raw_line.strip()
        if not line:
            continue
        if _SOURCE_INJECTION_RE.search(line):
            continue
        safe_lines.append(line)
    cleaned = re.sub(r"\s+", " ", " ".join(safe_lines)).strip()
    return cleaned[:max_len]


def classify_source_authority(url: str) -> tuple[AuthorityTier, str, bool]:
    """Classify domain strictly into official/authoritative tiers."""
    parsed = urlparse(url)
    host = (parsed.hostname or "").lower().rstrip(".")
    if any(host == d or host.endswith(f".{d}") for d in _TIER1_DOMAINS):
        return 1, "Official Gazette / State or Central Portal", True
    if any(host == d or host.endswith(f".{d}") for d in _TIER2_DOMAINS):
        return 2, "District / Municipal Official Portal", True
    if host.endswith(".gov.in") or any(host == d or host.endswith(f".{d}") for d in _TIER3_DOMAINS):
        return 3, "Official Press Release / Government Notice", True
    if any(host == d or host.endswith(f".{d}") for d in _SOCIAL_OR_FORWARD_DOMAINS):
        return 5, "Social / Unverified Forward (Not Authoritative)", False
    return 4, "News / Secondary Reference", False


def rank_and_verify_sources(
    candidates: list[RawSourceCandidate],
    *,
    allowed_hosts: tuple[str, ...] = DEFAULT_ALLOWED_PUBLIC_HOSTS,
) -> tuple[list[PublicInfoSource], dict[str, str]]:
    """Filter unsafe URLs, rank by authority tier, and assign stable s1..sN IDs."""
    validated: list[tuple[AuthorityTier, RawSourceCandidate, str, str, bool]] = []
    seen_urls: set[str] = set()
    for item in candidates:
        clean_url = item.url.strip()
        if not clean_url or clean_url in seen_urls:
            continue
        parsed = urlparse(clean_url)
        if parsed.scheme.lower() != "https" or not parsed.hostname:
            continue
        tier, label, verified_official = classify_source_authority(clean_url)
        # Allow validated HTTPS URLs while keeping SSRF safety check for IP/private hosts
        host = parsed.hostname.lower().rstrip(".")
        if host in {"localhost", "metadata.google.internal"} or host.startswith(
            ("127.", "10.", "192.168.", "169.254.")
        ):
            continue
        # Only mark verified_official=True when also passing strict official allowlist
        if verified_official and not is_safe_public_url(clean_url, allowed_hosts=allowed_hosts):
            verified_official = False
        seen_urls.add(clean_url)
        validated.append((tier, item, host, label, verified_official))

    validated.sort(key=lambda row: row[0])

    sources: list[PublicInfoSource] = []
    url_to_id: dict[str, str] = {}
    for idx, (tier, item, host, label, verified_official) in enumerate(validated[:10], start=1):
        source_id = f"s{idx}"
        safe_title = sanitize_external_snippet(item.title, max_len=240) or host
        safe_snippet = sanitize_external_snippet(item.snippet, max_len=360) or None
        sources.append(
            PublicInfoSource(
                source_id=source_id,
                title=safe_title,
                url=item.url.strip(),
                domain=host,
                authority_tier=tier,
                authority_label=label,
                published_date=item.published_date,
                effective_date=item.effective_date,
                verified_official=verified_official,
                snippet=safe_snippet,
            )
        )
        url_to_id[item.url.strip()] = source_id
    return sources, url_to_id


def infer_lifecycle_status(
    statement: str, explicit_status: PolicyLifecycleStatus
) -> PolicyLifecycleStatus:
    """Detect announced vs effective vs expired vs superseded conservatively."""
    if explicit_status != "unknown":
        return explicit_status
    low = statement.lower()
    if any(k in low for k in ("superseded", "replaced by", "withdrawn", "रद्द", "अधिक्रमित")):
        return "superseded"
    if any(k in low for k in ("expired", "closed on", "ended", "अंतिम तारीख समाप्त", "मुदत संपली")):
        return "expired"
    if any(k in low for k in ("effective from", "in force", "implemented", "लागू", "अंमलबजावणी")):
        return "effective"
    if any(k in low for k in ("announced", "cabinet approved", "proposed", "घोषणा", "जाहीर")):
        return "announced"
    return "unknown"


def verify_and_build_claims(
    raw_claims: list[RawClaimCandidate],
    sources: list[PublicInfoSource],
    url_to_id: dict[str, str],
) -> tuple[list[PublicInfoClaim], VerificationStatus]:
    """Attach strictly grounded source IDs, reject orphan claims, and detect conflicts."""
    if not sources:
        return [], "unverified"

    source_by_id = {s.source_id: s for s in sources}
    claims: list[PublicInfoClaim] = []
    statuses_seen: set[PolicyLifecycleStatus] = set()
    best_official_tier = min(s.authority_tier for s in sources)

    for raw in raw_claims[:10]:
        safe_stmt = sanitize_external_snippet(raw.statement, max_len=480)
        if not safe_stmt:
            continue
        linked_ids = [url_to_id[u] for u in raw.source_urls if u in url_to_id]
        if not linked_ids:
            # Grounding safeguard: bind to verified ranked sources or skip orphan unsourced claims
            continue
        linked_sources = [source_by_id[sid] for sid in linked_ids if sid in source_by_id]
        if not linked_sources:
            continue

        lifecycle = infer_lifecycle_status(safe_stmt, raw.status)
        statuses_seen.add(lifecycle)

        top_tier = min(s.authority_tier for s in linked_sources)
        if top_tier <= 2:
            v_label: VerificationStatus = (
                "announced" if lifecycle == "announced" else "officially_confirmed"
            )
        elif top_tier == 3:
            v_label = "announced" if lifecycle == "announced" else "officially_confirmed"
        elif top_tier == 4:
            v_label = "news_reported"
        else:
            v_label = "unverified"

        claims.append(
            PublicInfoClaim(
                statement=safe_stmt,
                status=lifecycle,
                verification_label=v_label,
                effective_date=raw.effective_date,
                expiry_or_deadline=raw.expiry_or_deadline,
                supersedes=raw.supersedes,
                source_ids=linked_ids[:8],
            )
        )

    # Detect disagreement across sources (e.g. effective vs announced/expired/superseded)
    has_conflict = len(statuses_seen - {"unknown"}) > 1 or any(
        "conflict" in (c.statement.lower()) or "disagree" in (c.statement.lower()) for c in claims
    )
    if has_conflict:
        for idx, c in enumerate(claims):
            claims[idx] = c.model_copy(
                update={
                    "verification_label": "conflicting",
                    "disagreement_note": (
                        "Official and secondary sources differ on current status; "
                        "verify with the numbered Tier 1/Tier 2 government source."
                    ),
                }
            )
        return claims, "conflicting"

    if best_official_tier <= 3 and any(s.verified_official for s in sources):
        if claims and all(c.status == "announced" for c in claims):
            return claims, "announced"
        return claims, "officially_confirmed"
    if best_official_tier == 4:
        return claims, "news_reported"
    return claims, "unverified"


def verification_summary_text(
    label: VerificationStatus,
    locale: SupportedLocale,
) -> str:
    """Non-color-only verification status label in English, Hindi, or Marathi."""
    labels: dict[VerificationStatus, dict[SupportedLocale, str]] = {
        "officially_confirmed": {
            "en": "Officially confirmed by government source",
            "hi": "सरकारी स्रोत से आधिकारिक रूप से पुष्ट",
            "mr": "शासकीय स्त्रोताद्वारे अधिकृतपणे पुष्ट",
        },
        "announced": {
            "en": "Officially announced (check effective date before relying)",
            "hi": "आधिकारिक रूप से घोषित (लागू होने की तिथि जांचें)",
            "mr": "अधिकृतपणे जाहीर (लागू होण्याची तारीख तपासा)",
        },
        "news_reported": {
            "en": "News reported — awaiting official gazette/portal confirmation",
            "hi": "समाचार रिपोर्ट — आधिकारिक राजपत्र/पोर्टल पुष्टि प्रतीक्षित",
            "mr": "बातमीनुसार माहिती — अधिकृत शासन निर्णय/पोर्टल पुष्टी प्रलंबित",
        },
        "conflicting": {
            "en": "Sources conflict — compare official notices below",
            "hi": "स्रोत आपस में भिन्न हैं — नीचे आधिकारिक सूचनाएं देखें",
            "mr": "स्त्रोतांमध्ये मतभेद आहेत — खालील अधिकृत सूचना तपासा",
        },
        "unverified": {
            "en": "Unable to verify with an official government source",
            "hi": "आधिकारिक सरकारी स्रोत से पुष्टि नहीं हो सकी",
            "mr": "अधिकृत शासकीय स्त्रोताद्वारे पुष्टी करता आली नाही",
        },
    }
    return labels[label].get(locale, labels[label]["en"])
