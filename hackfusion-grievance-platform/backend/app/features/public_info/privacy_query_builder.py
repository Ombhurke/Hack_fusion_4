"""Privacy-first query builder and outbound boundary guard for public info lookup (Module 03)."""

from __future__ import annotations

import ipaddress
import re
from dataclasses import dataclass
from datetime import datetime
from urllib.parse import urlparse
from zoneinfo import ZoneInfo

from app.features.public_info.schemas import (
    CitizenJourneyType,
    PublicInformationSearchInput,
    SupportedLocale,
)

IST_ZONE = ZoneInfo("Asia/Kolkata")

DEFAULT_ALLOWED_PUBLIC_HOSTS: tuple[str, ...] = (
    "gr.maharashtra.gov.in",
    "maharashtra.gov.in",
    "nanded.gov.in",
    "nandedwaghalacorporation.in",
    "pib.gov.in",
    "india.gov.in",
    "myscheme.gov.in",
    "lokrajya.maharashtra.gov.in",
    "ladakibahin.maharashtra.gov.in",
    "mahadbt.maharashtra.gov.in",
    "aaplesarkar.mahaonline.gov.in",
)

# Extra PII patterns beyond scrub_personal_data_for_cloud (Aadhaar, PAN, IFSC, app IDs, names, GPS)
_EXTRA_PII_PATTERNS: tuple[tuple[re.Pattern[str], str], ...] = (
    (re.compile(r"\bLS-\d{4}-[A-Z0-9]{4,12}\b", re.IGNORECASE), "[CASE_REF]"),
    (re.compile(r"\b[A-Z]{5}\d{4}[A-Z]\b"), "[PAN]"),
    (re.compile(r"\b[A-Z]{4}0[A-Z0-9]{6}\b"), "[IFSC]"),
    (re.compile(r"\b\d{4}[\s-]?\d{4}[\s-]?\d{4}\b"), "[AADHAAR]"),
    (
        re.compile(
            r"(?i)\b(?:application|app|beneficiary|account|ration|consumer|folio|ticket)\s*"
            r"(?:id|no\.?|number|#)?\s*[:#-]?\s*[A-Z0-9-]{4,20}\b"
        ),
        "[APP_ID]",
    ),
    (
        re.compile(
            r"(?:अर्ज|आवेदन|खाते|खाता|ग्राहक)\s*(?:क्रमांक|क्र\.?|नं\.?|नंबर|ID)?\s*[:#-]?\s*[A-Z0-9०-९-]{3,20}"
        ),
        "[APP_ID]",
    ),
    (
        re.compile(r"(-?\d{1,2}\.\d{4,})\s*,\s*(-?\d{1,3}\.\d{4,})"),
        "[GPS]",
    ),
    (
        re.compile(
            r"(?i)\b(?:house|flat|plot|door|ward\s*house)\s*(?:no\.?|number|#)?\s*[:#-]?\s*"
            r"[A-Z0-9/-]{1,12}\b"
        ),
        "[ADDRESS]",
    ),
    (
        re.compile(r"(?:घर|फ्लॅट|प्लॉट|मकान)\s*(?:क्र\.?|क्रमांक|नं\.?|नंबर)\s*[:#-]?\s*\S+"),
        "[ADDRESS]",
    ),
    (
        re.compile(
            r"(?i)\b(?:my name is|i am|this is|resident of)\s+([A-Z][a-z]+(?:\s+[A-Z][a-z]+){0,2})"
        ),
        "[PERSON]",
    ),
    (
        re.compile(r"(?:माझे नाव|माझं नाव|मेरा नाम)\s+[^\s,।.?!]+(?:\s+[^\s,।.?!]+){0,2}"),
        "[PERSON]",
    ),
    (
        re.compile(r"(?i)\b(?:account|bank)\s*(?:no\.?|number)?\s*[:#-]?\s*\d{6,18}\b"),
        "[BANK_ACCOUNT]",
    ),
)

# Forbidden residue check at outbound boundary
_BOUNDARY_FORBIDDEN_RE = re.compile(
    r"(?:\bLS-\d{4}-[A-Z0-9]{4,}\b|"
    r"[A-Za-z0-9._%+-]+@[A-Za-z0-9.-]+\.[A-Za-z]{2,}|"
    r"(?<!\d)(?:\+91[\s-]?)?[6-9]\d{9}(?!\d)|"
    r"\b\d{4}[\s-]?\d{4}[\s-]?\d{4}\b|"
    r"\b[A-Z]{5}\d{4}[A-Z]\b|"
    r"\b[A-Z]{4}0[A-Z0-9]{6}\b|"
    r"-?\d{1,2}\.\d{5,}\s*,\s*-?\d{1,3}\.\d{5,}|"
    r"\[(?:CASE_REF|PAN|IFSC|AADHAAR|APP_ID|GPS|ADDRESS|PERSON|BANK_ACCOUNT|REDACTED[^\]]*)\])",
    re.IGNORECASE,
)

# Canonical Marathi/Hindi/English topic normalizers
_SCHEME_PATTERNS: tuple[tuple[re.Pattern[str], str], ...] = (
    (
        re.compile(r"ladki\s*bahin|लाडकी\s*बहीण|लाडली\s*बहन|majhi\s*ladki", re.IGNORECASE),
        "Mukhyamantri Majhi Ladki Bahin Yojana",
    ),
    (
        re.compile(r"pm\s*kisan|पीएम\s*किसान", re.IGNORECASE),
        "PM-KISAN Samman Nidhi",
    ),
    (
        re.compile(
            r"shravan\s*bal|श्रावणबाळ|sanjay\s*gandhi\s*niradhar|संजय\s*गांधी\s*निराधार|pension|पेन्शन|पेंशन",
            re.IGNORECASE,
        ),
        "Maharashtra Social Security Pension Schemes",
    ),
    (
        re.compile(
            r"water\s*(?:supply|outage|cut|shutdown|timing)|पाणी\s*पुरवठा|पानी\s*(?:बंद|आपूर्ति|कटौती)|nal\s*yojana",
            re.IGNORECASE,
        ),
        "Municipal Water Supply Schedule & Outage Notice",
    ),
    (
        re.compile(
            r"road\s*closure|traffic\s*diversion|रस्ता\s*बंद|सड़क\s*बंद|bridge\s*repair", re.IGNORECASE
        ),
        "Road Closure & Traffic Diversion Notice",
    ),
    (
        re.compile(r"property\s*tax|घरपट्टी|मालमत्ता\s*कर|संपत्ति\s*कर", re.IGNORECASE),
        "Municipal Property Tax Policy",
    ),
    (
        re.compile(r"ration\s*card|रेशन\s*कार्ड|राशन\s*कार्ड", re.IGNORECASE),
        "Public Distribution Ration Card Rules",
    ),
    (
        re.compile(r"scholarship|शिष्यवृत्ती|छात्रवृत्ति|mahadbt|महाडीबीटी", re.IGNORECASE),
        "MahaDBT Scholarship Scheme",
    ),
    (
        re.compile(
            r"\bgr\b|government\s*resolution|शासन\s*निर्णय|शासनादेश|circular|परिपत्रक", re.IGNORECASE
        ),
        "Government Resolution / Official Circular",
    ),
    (
        re.compile(r"penalty|fine|notice|दंड|नोटीस|नोटिस|fee|शुल्क", re.IGNORECASE),
        "Official Civic Notice & Fee Rule",
    ),
)

_JURISDICTION_PATTERNS: tuple[tuple[re.Pattern[str], str], ...] = (
    (
        re.compile(
            r"nanded|नांदेड|नांदेड़|waghala|वाघाळा|deg?loor|kinwat|mukhed|bhokar|biloli|mudkhed|arghapur|ardhapur|kandhar|loha|hadgaon|himayatnagar|naigaon|dharmabad|umri|mahur",
            re.IGNORECASE,
        ),
        "Nanded, Maharashtra",
    ),
    (re.compile(r"maharashtra|महाराष्ट्र", re.IGNORECASE), "Maharashtra"),
    (re.compile(r"pune|पुणे", re.IGNORECASE), "Pune, Maharashtra"),
    (re.compile(r"mumbai|मुंबई", re.IGNORECASE), "Mumbai, Maharashtra"),
    (re.compile(r"india|central|केंद्र|भारत", re.IGNORECASE), "India"),
)

_PERSONAL_INTENT_RE = re.compile(
    r"(?i)(?:\bmy\s+(?:grievance|complaint|application|status|pension|case|benefit|installment)\b|"
    r"\bstopped\s+(?:for\s+me|my)\b|\bLS-\d{4}-|\btrack\s+my\b|"
    r"माझी\s*(?:तक्रार|अर्ज|पेन्शन)|माझा\s*अर्ज|मेरी\s*(?:शिकायत|अर्जी|पेंशन)|"
    r"बंद\s*झाली|क्यों\s*बंद|why\s+was\s+my)",
    re.IGNORECASE,
)

_RUMOUR_RE = re.compile(
    r"(?i)(?:whatsapp|forward(?:ed)?|viral|rumou?r|fake\s*news|is\s+it\s+true|"
    r"खरं\s*आहे\s*का|अफवा|व्हॉट्सॲप|फॉरवर्ड|सच\s*है\s*क्या|अफवाह|फॉरवर्डेड)",
    re.IGNORECASE,
)

_OUTAGE_OR_NOTICE_RE = re.compile(
    r"(?i)(?:outage|cut|shutdown|closure|diversion|broken|no\s+water|blocked|"
    r"पाणी\s*बंद|रस्ता\s*बंद|पानी\s*बंद|सड़क\s*बंद|notice|नोटीस|नोटिस)",
    re.IGNORECASE,
)

_DISPUTE_OR_DRAFT_RE = re.compile(
    r"(?i)(?:wrong|dispute|incorrect|unfair|draft\s+(?:a\s+)?grievance|file\s+(?:a\s+)?complaint|"
    r"चूक|तक्रार\s*नोंदव|शिकायत\s*दर्ज|चुनौती)",
    re.IGNORECASE,
)

_CHANGE_COMPARISON_RE = re.compile(
    r"(?i)(?:changed|new\s+rule|latest\s+rule|amended|updated|before|old\s+vs\s+new|"
    r"बदल|नवीन\s*नियम|नया\s*नियम|संशोधित)",
    re.IGNORECASE,
)

_DATE_SENSITIVE_RE = re.compile(
    r"(?i)(?:\btoday\b|\bnow\b|\bcurrent(?:ly)?\b|\bthis\s+(?:week|month|year)\b|"
    r"\blast\s+date\b|\bdeadline\b|\b202\d\b|आज|सध्या|अभी|वर्तमान|अंतिम\s*तारीख|शेवटची\s*तारीख)",
    re.IGNORECASE,
)


class PrivacyBoundaryError(ValueError):
    """Raised when a query or URL violates strict outbound privacy/SSRF rules."""


@dataclass(frozen=True)
class PreparedPublicQuery:
    """Result of preparing a citizen turn for public information lookup."""

    sanitized_input: PublicInformationSearchInput | None
    needs_context: bool
    clarifying_question: str | None
    has_personal_component: bool
    journey_type: CitizenJourneyType
    resolved_date_ist: str
    scrubbed_count: int


def resolve_ist_date(now: datetime | None = None) -> str:
    """Resolve current calendar date strictly in Asia/Kolkata IST."""
    ref = now or datetime.now(IST_ZONE)
    if ref.tzinfo is None:
        ref = ref.replace(tzinfo=IST_ZONE)
    else:
        ref = ref.astimezone(IST_ZONE)
    return ref.strftime("%Y-%m-%d")


def scrub_text_for_public_query(text: str) -> tuple[str, int]:
    """Strip personal identifiers, private URLs, IDs, coordinates, and secrets."""
    from app.features.ai_support.guardrails import scrub_personal_data_for_cloud

    cleaned = scrub_personal_data_for_cloud(text)
    scrub_count = 1 if cleaned != text else 0
    for pattern, token in _EXTRA_PII_PATTERNS:
        next_cleaned, count = pattern.subn(token, cleaned)
        if count > 0:
            scrub_count += count
            cleaned = next_cleaned
    # Strip any remaining raw URLs unless validated separately
    url_pattern = re.compile(r"https?://[^\s<>\"']+", re.IGNORECASE)
    cleaned, url_count = url_pattern.subn(" ", cleaned)
    scrub_count += url_count
    # Remove bracketed placeholder markers completely from public search query
    cleaned = re.sub(r"\[[A-Z0-9_ -]+\]", " ", cleaned)
    cleaned = re.sub(r"\s+", " ", cleaned).strip()
    return cleaned, scrub_count


def is_safe_public_url(
    raw_url: str,
    *,
    allowed_hosts: tuple[str, ...] = DEFAULT_ALLOWED_PUBLIC_HOSTS,
) -> bool:
    """Verify HTTPS scheme, block localhost/private IPs/metadata hosts, and check allowlist."""
    try:
        parsed = urlparse(raw_url.strip())
    except ValueError:
        return False
    if parsed.scheme.lower() != "https" or not parsed.netloc:
        return False
    if parsed.username or parsed.password:
        return False
    host = (parsed.hostname or "").lower().rstrip(".")
    if not host or host in {"localhost", "metadata.google.internal"}:
        return False
    try:
        ip_obj = ipaddress.ip_address(host)
        if (
            ip_obj.is_private
            or ip_obj.is_loopback
            or ip_obj.is_link_local
            or ip_obj.is_multicast
            or ip_obj.is_reserved
        ):
            return False
    except ValueError:
        pass
    # Block literal private IP strings even with odd formatting
    if host.startswith(("127.", "10.", "192.168.", "169.254.", "0.")):
        return False
    if host.endswith(".gov.in") or host.endswith(".nic.in"):
        return True
    return any(host == allowed or host.endswith(f".{allowed}") for allowed in allowed_hosts)


def validate_outbound_public_query(
    query: PublicInformationSearchInput,
    *,
    allowed_hosts: tuple[str, ...] = DEFAULT_ALLOWED_PUBLIC_HOSTS,
) -> None:
    """Final deterministic guard before any external search provider call."""
    fields_to_check = [
        query.topic,
        query.scheme_or_service or "",
        query.jurisdiction or "",
        query.date_context or "",
        query.sanitized_query_text,
    ]
    for value in fields_to_check:
        if _BOUNDARY_FORBIDDEN_RE.search(value):
            raise PrivacyBoundaryError("Outbound public query contained forbidden PII pattern.")
        if "http://" in value.lower() or "https://" in value.lower():
            raise PrivacyBoundaryError("Outbound public query text may not embed raw URLs.")
    for target in query.url_targets:
        if not is_safe_public_url(target, allowed_hosts=allowed_hosts):
            raise PrivacyBoundaryError("URL target rejected by HTTPS/allowlist SSRF policy.")


def _extract_scheme_or_service(text: str) -> str | None:
    for pattern, canonical in _SCHEME_PATTERNS:
        if pattern.search(text):
            return canonical
    return None


def _extract_jurisdiction(text: str) -> str | None:
    for pattern, canonical in _JURISDICTION_PATTERNS:
        if pattern.search(text):
            return canonical
    return None


def _detect_journey_type(
    raw_text: str,
    *,
    has_personal_component: bool,
) -> CitizenJourneyType:
    if _RUMOUR_RE.search(raw_text):
        return "rumour_verification"
    if has_personal_component and re.search(
        r"(?i)(?:benefit|pension|installment|scheme|stopped|हप्ता|पेन्शन|पेंशन|लाभ|किस्त|बंद)",
        raw_text,
    ):
        return "stopped_benefits_separation"
    if _DISPUTE_OR_DRAFT_RE.search(raw_text) and re.search(
        r"(?i)(?:notice|fine|penalty|fee|bill|rule|नोटीस|नोटिस|दंड)", raw_text
    ):
        return "notice_dispute_draft"
    if _OUTAGE_OR_NOTICE_RE.search(raw_text):
        return "service_outage_notice"
    if _CHANGE_COMPARISON_RE.search(raw_text):
        return "policy_change_comparison"
    if re.search(
        r"(?i)(?:eligib|document|apply|scheme|yojana|पात्र|कागदपत्र|योजना|दस्तावेज)", raw_text
    ):
        return "scheme_discovery"
    return "general_public_query"


def _localized_clarification(
    missing_kind: str,
    locale: SupportedLocale,
) -> str:
    messages: dict[str, dict[SupportedLocale, str]] = {
        "scheme_and_district": {
            "en": (
                "Which government scheme, civic service, or district/municipal area are you "
                "asking about so I can check official notices accurately?"
            ),
            "hi": (
                "कृपया बताएं कि आप किस सरकारी योजना, नागरिक सेवा या जिले/नगर निकाय के बारे में "
                "पूछ रहे हैं, ताकि मैं आधिकारिक सूचना जांच सकूं।"
            ),
            "mr": (
                "कृपया आपण कोणत्या शासकीय योजना, नागरी सेवा किंवा जिल्हा/महानगरपालिकेबद्दल विचारत "
                "आहात ते सांगा, म्हणजे मी अधिकृत माहिती तपासू शकेन."
            ),
        },
        "district_or_body": {
            "en": (
                "Which district, taluka, or municipal corporation (for example, Nanded) "
                "does this local service notice apply to?"
            ),
            "hi": "यह स्थानीय सेवा सूचना किस जिले, तालुका या नगर निगम (जैसे नांदेड़) से संबंधित है?",
            "mr": "ही स्थानिक सेवा सूचना कोणत्या जिल्हा, तालुका किंवा महानगरपालिकेशी (उदा. नांदेड) संबंधित आहे?",
        },
        "date_or_rule": {
            "en": (
                "Are you asking about the rules currently active today, "
                "or an earlier year's circular?"
            ),
            "hi": "क्या आप आज लागू नियमों के बारे में पूछ रहे हैं या किसी पिछले वर्ष के परिपत्र के बारे में?",
            "mr": "आपण आज लागू असलेल्या नियमांबद्दल विचारत आहात की मागील वर्षाच्या परिपत्रकाबद्दल?",
        },
    }
    return messages.get(missing_kind, messages["scheme_and_district"]).get(
        locale, messages["scheme_and_district"]["en"]
    )


def prepare_public_information_query(
    *,
    raw_query: str,
    topic: str | None = None,
    scheme_or_service: str | None = None,
    jurisdiction: str | None = None,
    date_context: str | None = None,
    locale: SupportedLocale = "en",
    url_targets: list[str] | None = None,
    allowed_hosts: tuple[str, ...] = DEFAULT_ALLOWED_PUBLIC_HOSTS,
    now: datetime | None = None,
) -> PreparedPublicQuery:
    """Distill citizen turn into a stripped, context-checked public search structure."""
    resolved_date_ist = resolve_ist_date(now)
    has_personal_component = bool(_PERSONAL_INTENT_RE.search(raw_query))
    journey_type = _detect_journey_type(raw_query, has_personal_component=has_personal_component)

    scrubbed_raw, scrub_count = scrub_text_for_public_query(raw_query)
    detected_scheme = scheme_or_service or _extract_scheme_or_service(raw_query)
    detected_jurisdiction = jurisdiction or _extract_jurisdiction(raw_query)

    # Filter only safe public HTTPS URLs
    safe_urls = [
        u.strip()
        for u in (url_targets or [])
        if u and is_safe_public_url(u, allowed_hosts=allowed_hosts)
    ][:3]

    # Clarification checks before spending an external search
    is_vague_generic = bool(
        re.fullmatch(
            r"(?i)\s*(?:check\s+rules?|eligible\??|scheme\s+details\??|latest\s+update\??|"
            r"is\s+there\s+any\s+change\??|water\s+outage\??|road\s+closed\??|"
            r"नियम\s*बताओ|पात्रता\??|माहिती\s*द्या)\s*",
            scrubbed_raw,
        )
    )
    if (not detected_scheme and is_vague_generic) or len(scrubbed_raw) < 4:
        return PreparedPublicQuery(
            sanitized_input=None,
            needs_context=True,
            clarifying_question=_localized_clarification("scheme_and_district", locale),
            has_personal_component=has_personal_component,
            journey_type=journey_type,
            resolved_date_ist=resolved_date_ist,
            scrubbed_count=scrub_count,
        )

    if journey_type == "service_outage_notice" and not detected_jurisdiction:
        return PreparedPublicQuery(
            sanitized_input=None,
            needs_context=True,
            clarifying_question=_localized_clarification("district_or_body", locale),
            has_personal_component=has_personal_component,
            journey_type=journey_type,
            resolved_date_ist=resolved_date_ist,
            scrubbed_count=scrub_count,
        )

    # Build sanitized minimal search topic (never raw PII-bearing sentence)
    clean_topic_source = topic or detected_scheme or scrubbed_raw
    clean_topic, extra_scrubs = scrub_text_for_public_query(clean_topic_source)
    scrub_count += extra_scrubs
    if not clean_topic:
        clean_topic = detected_scheme or "Maharashtra civic scheme policy"
    clean_topic = clean_topic[:180]

    effective_jurisdiction = detected_jurisdiction or "Maharashtra"
    effective_date_ctx = date_context
    if not effective_date_ctx and _DATE_SENSITIVE_RE.search(raw_query):
        effective_date_ctx = f"as of {resolved_date_ist} (IST)"

    query_parts = [clean_topic]
    if detected_scheme and detected_scheme.lower() not in clean_topic.lower():
        query_parts.append(detected_scheme)
    if effective_jurisdiction.lower() not in clean_topic.lower():
        query_parts.append(effective_jurisdiction)
    if effective_date_ctx:
        query_parts.append(effective_date_ctx)
    elif resolved_date_ist not in clean_topic:
        query_parts.append(resolved_date_ist)

    sanitized_query_text = " ".join(part.strip() for part in query_parts if part.strip())[:280]

    # Strip any residual personal-pronoun phrasing like "my/for me" from query text
    sanitized_query_text = re.sub(
        r"(?i)\b(?:for me|my|माझी|माझा|मेरी|मेरा|why was)\b", "", sanitized_query_text
    )
    sanitized_query_text = re.sub(r"\s+", " ", sanitized_query_text).strip() or clean_topic

    candidate = PublicInformationSearchInput(
        topic=clean_topic,
        scheme_or_service=detected_scheme,
        jurisdiction=effective_jurisdiction,
        locale=locale,
        date_context=effective_date_ctx,
        resolved_date_ist=resolved_date_ist,
        include_url_context=bool(safe_urls),
        url_targets=safe_urls,
        journey_type=journey_type,
        sanitized_query_text=sanitized_query_text,
    )
    validate_outbound_public_query(candidate, allowed_hosts=allowed_hosts)
    return PreparedPublicQuery(
        sanitized_input=candidate,
        needs_context=False,
        clarifying_question=None,
        has_personal_component=has_personal_component,
        journey_type=journey_type,
        resolved_date_ist=resolved_date_ist,
        scrubbed_count=scrub_count,
    )
