"""Public Information Search service with bounds, resilience, and EN/HI/MR localization."""

from __future__ import annotations

import asyncio
import logging
import time
import uuid
from collections import deque
from dataclasses import dataclass
from datetime import datetime
from urllib.parse import quote_plus

from app.features.ai_support.config import AiSupportSettings, get_ai_support_settings
from app.features.ai_support.provider import ProviderCircuitBreaker
from app.features.public_info.authority_ranking import (
    rank_and_verify_sources,
    verification_summary_text,
    verify_and_build_claims,
)
from app.features.public_info.privacy_query_builder import (
    DEFAULT_ALLOWED_PUBLIC_HOSTS,
    IST_ZONE,
    PrivacyBoundaryError,
    prepare_public_information_query,
    resolve_ist_date,
)
from app.features.public_info.provider import (
    DisabledPublicSearchProvider,
    GoogleGenAIPublicSearchProvider,
    PublicSearchProvider,
    PublicSearchProviderError,
    build_safe_search_attribution,
)
from app.features.public_info.schemas import (
    CitizenJourneyType,
    PublicInfoMetricsSnapshot,
    PublicInfoNextAction,
    PublicInformationSearchResult,
    SearchSuggestionChip,
    SupportedLocale,
    VerificationStatus,
)

logger = logging.getLogger("loksuno.public_info.service")


class SlidingWindowCounter:
    """Thread-safe/asyncio-safe sliding-window rate tracker."""

    def __init__(self, *, max_requests: int, window_seconds: int = 60) -> None:
        self._max_requests = max_requests
        self._window_seconds = window_seconds
        self._events: dict[str, deque[float]] = {}

    def allow(self, key: str, *, now: float | None = None) -> bool:
        ts = time.monotonic() if now is None else now
        bucket = self._events.setdefault(key, deque())
        cutoff = ts - self._window_seconds
        while bucket and bucket[0] <= cutoff:
            bucket.popleft()
        if len(bucket) >= self._max_requests:
            return False
        bucket.append(ts)
        return True


def _localized_text(
    key: str,
    locale: SupportedLocale,
    **kwargs: object,
) -> str:
    table: dict[str, dict[SupportedLocale, str]] = {
        "unavailable_disabled": {
            "en": (
                "Live official web search is currently turned off. You can check the official "
                "government portal directly or continue drafting or tracking a grievance here."
            ),
            "hi": (
                "लाइव आधिकारिक वेब खोज अभी बंद है। आप सीधे आधिकारिक सरकारी पोर्टल देख सकते हैं "
                "या यहां शिकायत ड्राफ्ट या ट्रैक करना जारी रख सकते हैं।"
            ),
            "mr": (
                "थेट अधिकृत वेब शोध सध्या बंद आहे. आपण थेट अधिकृत शासकीय पोर्टल तपासू शकता "
                "किंवा येथे तक्रार मसुदा तयार करणे अथवा स्थिती तपासणे सुरू ठेवू शकता."
            ),
        },
        "unavailable_provider": {
            "en": (
                "Live public search is temporarily unavailable. You can verify directly on the "
                "official portal or continue with your grievance draft without waiting."
            ),
            "hi": (
                "लाइव सार्वजनिक खोज अस्थायी रूप से अनुपलब्ध है। आप सीधे आधिकारिक पोर्टल पर जांच "
                "सकते हैं या बिना रुके अपना शिकायत ड्राफ्ट जारी रख सकते हैं।"
            ),
            "mr": (
                "थेट सार्वजनिक शोध तात्पुरता उपलब्ध नाही. आपण थेट अधिकृत पोर्टलवर तपासू शकता "
                "किंवा न थांबता आपला तक्रार मसुदा पुढे नेऊ शकता."
            ),
        },
        "rate_limited": {
            "en": (
                "Public information lookup is busy right now. Please try again in a minute "
                "or open the official portal."
            ),
            "hi": (
                "सार्वजनिक जानकारी खोज अभी व्यस्त है। कृपया एक मिनट बाद प्रयास करें "
                "या आधिकारिक पोर्टल खोलें।"
            ),
            "mr": (
                "सार्वजनिक माहिती शोध सध्या व्यस्त आहे. कृपया एक मिनिटाने पुन्हा प्रयत्न करा "
                "किंवा अधिकृत पोर्टल उघडा."
            ),
        },
        "insufficient_evidence": {
            "en": (
                "Unable to verify this from an official government source right now. Treat "
                "unverified forwards cautiously, or check the official Maharashtra / Nanded portal."
            ),
            "hi": (
                "फिलहाल किसी आधिकारिक सरकारी स्रोत से इसकी पुष्टि नहीं हो सकी। अपुष्ट फॉरवर्ड पर "
                "भरोसा न करें और आधिकारिक महाराष्ट्र / नांदेड़ पोर्टल पर जांच करें।"
            ),
            "mr": (
                "सध्या अधिकृत शासकीय स्त्रोताद्वारे याची पुष्टी होऊ शकली नाही. अपुष्ट फॉरवर्डवर "
                "विश्वास ठेवू नका आणि अधिकृत महाराष्ट्र / नांदेड पोर्टलवर तपासा."
            ),
        },
        "mixed_personal_notice": {
            "en": (
                "Personal benefit or grievance status is separate and was NOT sent to web search. "
                "Sign in or use My Grievances / Public Track to inspect your own case record."
            ),
            "hi": (
                "आपके व्यक्तिगत लाभ या शिकायत की स्थिति अलग रखी गई है और वेब खोज में नहीं भेजी गई। "
                "अपने केस की जांच के लिए साइन इन करें या मेरी शिकायतें / पब्लिक ट्रैक उपयोग करें।"
            ),
            "mr": (
                "तुमच्या वैयक्तिक लाभाची किंवा तक्रारीची स्थिती वेगळी ठेवली असून वेब शोधात पाठवली नाही. "
                "तुमच्या अर्जाची स्थिती पाहण्यासाठी साइन इन करा किंवा माझ्या तक्रारी / पब्लिक ट्रॅक वापरा."
            ),
        },
        "rumour_unverified": {
            "en": (
                "No official government order confirms this forwarded claim. Do not share personal "
                "details or pay fees on unverified links."
            ),
            "hi": (
                "इस फॉरवर्ड किए गए दावे की कोई आधिकारिक सरकारी पुष्टि नहीं मिली है। अपुष्ट लिंक पर "
                "व्यक्तिगत जानकारी या शुल्क साझा न करें।"
            ),
            "mr": (
                "या फॉरवर्ड केलेल्या दाव्याची कोणतीही अधिकृत शासकीय पुष्टी आढळली नाही. अपुष्ट लिंकवर "
                "वैयक्तिक माहिती किंवा शुल्क देऊ नका."
            ),
        },
        "rumour_confirmed_false_warning": {
            "en": (
                "Always cross-check the official Government Resolution or municipal notice below "
                "before acting."
            ),
            "hi": "कार्रवाई करने से पहले नीचे दिए गए आधिकारिक शासनादेश या नगर सूचना की जांच अवश्य करें।",
            "mr": "कोणतीही कृती करण्यापूर्वी खाली दिलेला अधिकृत शासन निर्णय किंवा महापालिका सूचना तपासा.",
        },
        "outage_draft_disclaimer": {
            "en": (
                "Public outage notices do not create a personal grievance automatically; if your "
                "area is still affected, you can draft or file an individual grievance below."
            ),
            "hi": (
                "सार्वजनिक कटौती सूचना से व्यक्तिगत शिकायत अपने-आप दर्ज नहीं होती; यदि आपका क्षेत्र "
                "प्रभावित है तो आप नीचे अलग शिकायत दर्ज कर सकते हैं।"
            ),
            "mr": (
                "सार्वजनिक पाणी/रस्ता सूचनेमुळे वैयक्तिक तक्रार आपोआप नोंदवली जात नाही; तुमचा भाग "
                "अजूनही बाधित असल्यास आपण खाली स्वतंत्र तक्रार नोंदवू शकता."
            ),
        },
    }
    raw = table[key].get(locale, table[key]["en"])
    return raw.format(**kwargs) if kwargs else raw


def _build_next_actions(
    *,
    journey_type: CitizenJourneyType,
    locale: SupportedLocale,
    has_personal_component: bool,
    fallback_portal: bool,
) -> list[PublicInfoNextAction]:
    labels: dict[str, dict[SupportedLocale, str]] = {
        "check_case": {
            "en": "Check My Grievance Status",
            "hi": "मेरी शिकायत स्थिति देखें",
            "mr": "माझ्या तक्रारीची स्थिती पहा",
        },
        "track_case": {
            "en": "Track by Reference",
            "hi": "रेफरेंस से ट्रैक करें",
            "mr": "संदर्भ क्रमांकाने ट्रॅक करा",
        },
        "draft_grievance": {
            "en": "Draft Grievance for This Issue",
            "hi": "इस विषय पर शिकायत ड्राफ्ट करें",
            "mr": "या विषयासाठी तक्रार मसुदा तयार करा",
        },
        "open_services": {
            "en": "Civic Services Directory",
            "hi": "नागरिक सेवा निर्देशिका",
            "mr": "नागरी सेवा निर्देशिका",
        },
        "open_portal": {
            "en": "Open Official Maharashtra GR Portal",
            "hi": "आधिकारिक महाराष्ट्र जीआर पोर्टल खोलें",
            "mr": "अधिकृत महाराष्ट्र शासन निर्णय पोर्टल उघडा",
        },
    }

    def lbl(k: str) -> str:
        return labels[k].get(locale, labels[k]["en"])

    actions: list[PublicInfoNextAction] = []
    if has_personal_component or journey_type == "stopped_benefits_separation":
        actions.append(
            PublicInfoNextAction(
                action_id="my_grievances",
                label=lbl("check_case"),
                kind="check_case",
                route="/portal?view=my_grievances",
            )
        )
        actions.append(
            PublicInfoNextAction(
                action_id="public_track",
                label=lbl("track_case"),
                kind="navigate",
                route="/track",
            )
        )
    if journey_type in {
        "service_outage_notice",
        "notice_dispute_draft",
        "stopped_benefits_separation",
    }:
        actions.append(
            PublicInfoNextAction(
                action_id="draft_grievance",
                label=lbl("draft_grievance"),
                kind="draft_grievance",
                route="/portal?view=new_grievance",
            )
        )
    if journey_type == "scheme_discovery":
        actions.append(
            PublicInfoNextAction(
                action_id="services_directory",
                label=lbl("open_services"),
                kind="navigate",
                route="/services",
            )
        )
    if fallback_portal or not actions:
        actions.append(
            PublicInfoNextAction(
                action_id="official_gr_portal",
                label=lbl("open_portal"),
                kind="open_portal",
                route="https://gr.maharashtra.gov.in/1145/Government-Resolutions",
            )
        )
    return actions[:4]


@dataclass
class _ServiceMetrics:
    total_lookup_requests: int = 0
    answered_count: int = 0
    needs_context_count: int = 0
    insufficient_evidence_count: int = 0
    unavailable_count: int = 0
    privacy_blocks_count: int = 0
    rate_limited_count: int = 0


class PublicInformationService:
    """Bounded, privacy-first public policy/scheme search orchestrator."""

    def __init__(
        self,
        *,
        settings: AiSupportSettings | None = None,
        provider: PublicSearchProvider | None = None,
    ) -> None:
        self._settings = settings or get_ai_support_settings()
        self._allowed_hosts = (
            tuple(
                h.strip().lower()
                for h in self._settings.public_info_allowed_hosts.split(",")
                if h.strip()
            )
            or DEFAULT_ALLOWED_PUBLIC_HOSTS
        )

        if provider is not None:
            self._provider: PublicSearchProvider = provider
        elif self._settings.public_information_lookup_enabled and self._settings.api_key:
            self._provider = GoogleGenAIPublicSearchProvider(
                api_key=self._settings.api_key,
                model=self._settings.public_info_model,
                allowed_hosts=self._allowed_hosts,
            )
        else:
            self._provider = DisabledPublicSearchProvider()

        self._semaphore = asyncio.Semaphore(self._settings.public_info_max_concurrency)
        self._user_limiter = SlidingWindowCounter(
            max_requests=self._settings.public_info_rate_limit_per_user_per_minute
        )
        self._global_limiter = SlidingWindowCounter(
            max_requests=self._settings.public_info_rate_limit_global_per_minute
        )
        self._breaker = ProviderCircuitBreaker(
            failure_threshold=self._settings.public_info_circuit_breaker_threshold,
            cooldown_seconds=self._settings.public_info_circuit_breaker_cooldown_seconds,
        )
        self._metrics = _ServiceMetrics()

    @property
    def is_lookup_enabled(self) -> bool:
        return bool(self._settings.public_information_lookup_enabled)

    def metrics_snapshot(
        self,
        *,
        pending_review_count: int = 0,
        published_versions_count: int = 0,
    ) -> PublicInfoMetricsSnapshot:
        return PublicInfoMetricsSnapshot(
            lookup_enabled=self._settings.public_information_lookup_enabled,
            monitoring_enabled=self._settings.policy_monitoring_enabled,
            publication_enabled=self._settings.policy_publication_enabled,
            notifications_enabled=self._settings.policy_notifications_enabled,
            total_lookup_requests=self._metrics.total_lookup_requests,
            answered_count=self._metrics.answered_count,
            needs_context_count=self._metrics.needs_context_count,
            insufficient_evidence_count=self._metrics.insufficient_evidence_count,
            unavailable_count=self._metrics.unavailable_count,
            privacy_blocks_count=self._metrics.privacy_blocks_count,
            rate_limited_count=self._metrics.rate_limited_count,
            circuit_breaker_state=self._breaker.state,
            pending_review_count=pending_review_count,
            published_versions_count=published_versions_count,
        )

    def _timestamp_fields(self, now: datetime | None = None) -> tuple[str, str, str]:
        ref = (now or datetime.now(IST_ZONE)).astimezone(IST_ZONE)
        return (
            ref.isoformat(timespec="seconds"),
            ref.strftime("%d %b %Y, %I:%M %p IST"),
            resolve_ist_date(ref),
        )

    async def lookup(
        self,
        *,
        raw_query: str,
        actor_key: str = "anonymous",
        locale: SupportedLocale = "en",
        topic: str | None = None,
        scheme_or_service: str | None = None,
        jurisdiction: str | None = None,
        date_context: str | None = None,
        url_targets: list[str] | None = None,
        correlation_id: str | None = None,
        now: datetime | None = None,
    ) -> PublicInformationSearchResult:
        corr = correlation_id or f"pub_{uuid.uuid4().hex[:12]}"
        self._metrics.total_lookup_requests += 1
        checked_at, checked_display, resolved_ist = self._timestamp_fields(now)

        try:
            prepared = prepare_public_information_query(
                raw_query=raw_query,
                topic=topic,
                scheme_or_service=scheme_or_service,
                jurisdiction=jurisdiction,
                date_context=date_context,
                locale=locale,
                url_targets=url_targets,
                allowed_hosts=self._allowed_hosts,
                now=now,
            )
        except PrivacyBoundaryError:
            self._metrics.privacy_blocks_count += 1
            self._metrics.unavailable_count += 1
            logger.warning("public_info.privacy_blocked correlation_id=%s", corr)
            return PublicInformationSearchResult(
                answer=_localized_text("unavailable_provider", locale),
                checked_at=checked_at,
                checked_at_display=checked_display,
                jurisdiction=jurisdiction or "Maharashtra",
                resolved_date_ist=resolved_ist,
                result_state="unavailable",
                verification_label="unverified",
                verification_summary=verification_summary_text("unverified", locale),
                next_actions=_build_next_actions(
                    journey_type="general_public_query",
                    locale=locale,
                    has_personal_component=False,
                    fallback_portal=True,
                ),
                fallback_to_official_portal=True,
                correlation_id=corr,
            )

        mixed_notice = (
            _localized_text("mixed_personal_notice", locale)
            if prepared.has_personal_component
            else None
        )

        # Clarifying context check (Module 02)
        if prepared.needs_context or prepared.sanitized_input is None:
            self._metrics.needs_context_count += 1
            q_text = prepared.clarifying_question or "Please specify the scheme and district."
            return PublicInformationSearchResult(
                answer=q_text,
                checked_at=checked_at,
                checked_at_display=checked_display,
                jurisdiction=jurisdiction,
                resolved_date_ist=prepared.resolved_date_ist,
                result_state="needs_context",
                clarifying_question=q_text,
                verification_label="unverified",
                verification_summary=verification_summary_text("unverified", locale),
                next_actions=_build_next_actions(
                    journey_type=prepared.journey_type,
                    locale=locale,
                    has_personal_component=prepared.has_personal_component,
                    fallback_portal=False,
                ),
                journey_type=prepared.journey_type,
                mixed_personal_notice=mixed_notice,
                correlation_id=corr,
            )

        # Flag OFF -> zero external requests (Module 12)
        if not self._settings.public_information_lookup_enabled:
            self._metrics.unavailable_count += 1
            return PublicInformationSearchResult(
                answer=_localized_text("unavailable_disabled", locale),
                checked_at=checked_at,
                checked_at_display=checked_display,
                jurisdiction=prepared.sanitized_input.jurisdiction,
                resolved_date_ist=prepared.resolved_date_ist,
                result_state="unavailable",
                verification_label="unverified",
                verification_summary=verification_summary_text("unverified", locale),
                next_actions=_build_next_actions(
                    journey_type=prepared.journey_type,
                    locale=locale,
                    has_personal_component=prepared.has_personal_component,
                    fallback_portal=True,
                ),
                disclaimer=_localized_text("outage_draft_disclaimer", locale)
                if prepared.journey_type == "service_outage_notice"
                else None,
                journey_type=prepared.journey_type,
                mixed_personal_notice=mixed_notice,
                fallback_to_official_portal=True,
                correlation_id=corr,
            )

        # Rate limits & circuit breaker (Module 11)
        if not self._user_limiter.allow(actor_key) or not self._global_limiter.allow("global"):
            self._metrics.rate_limited_count += 1
            self._metrics.unavailable_count += 1
            logger.warning("public_info.rate_limited correlation_id=%s", corr)
            return PublicInformationSearchResult(
                answer=_localized_text("rate_limited", locale),
                checked_at=checked_at,
                checked_at_display=checked_display,
                jurisdiction=prepared.sanitized_input.jurisdiction,
                resolved_date_ist=prepared.resolved_date_ist,
                result_state="unavailable",
                verification_label="unverified",
                verification_summary=verification_summary_text("unverified", locale),
                next_actions=_build_next_actions(
                    journey_type=prepared.journey_type,
                    locale=locale,
                    has_personal_component=prepared.has_personal_component,
                    fallback_portal=True,
                ),
                journey_type=prepared.journey_type,
                mixed_personal_notice=mixed_notice,
                fallback_to_official_portal=True,
                correlation_id=corr,
            )

        if not self._breaker.allow_primary():
            self._metrics.unavailable_count += 1
            logger.warning("public_info.circuit_open correlation_id=%s", corr)
            return PublicInformationSearchResult(
                answer=_localized_text("unavailable_provider", locale),
                checked_at=checked_at,
                checked_at_display=checked_display,
                jurisdiction=prepared.sanitized_input.jurisdiction,
                resolved_date_ist=prepared.resolved_date_ist,
                result_state="unavailable",
                verification_label="unverified",
                verification_summary=verification_summary_text("unverified", locale),
                next_actions=_build_next_actions(
                    journey_type=prepared.journey_type,
                    locale=locale,
                    has_personal_component=prepared.has_personal_component,
                    fallback_portal=True,
                ),
                journey_type=prepared.journey_type,
                mixed_personal_notice=mixed_notice,
                fallback_to_official_portal=True,
                correlation_id=corr,
            )

        # Execute bounded search: 12s interactive budget, max 1 transient retry
        budget = float(self._settings.public_info_timeout_seconds)
        start_ts = time.monotonic()
        raw_out = None
        last_err: PublicSearchProviderError | None = None

        async with self._semaphore:
            for attempt in range(2):
                elapsed = time.monotonic() - start_ts
                remaining = budget - elapsed
                if remaining <= 0.4:
                    break
                try:
                    raw_out = await self._provider.search(
                        prepared.sanitized_input,
                        timeout_seconds=remaining,
                        correlation_id=corr,
                    )
                    self._breaker.record_success()
                    last_err = None
                    break
                except asyncio.CancelledError:
                    raise
                except PublicSearchProviderError as exc:
                    last_err = exc
                    if exc.code == "privacy_blocked":
                        self._metrics.privacy_blocks_count += 1
                        break
                    self._breaker.record_failure()
                    if not exc.retryable or attempt == 1:
                        break
                    # Respect Retry-After if feasible within interactive budget
                    delay = exc.retry_after_seconds if exc.retry_after_seconds is not None else 0.2
                    elapsed_after = time.monotonic() - start_ts
                    if delay > (budget - elapsed_after - 0.5):
                        break
                    if delay > 0:
                        await asyncio.sleep(delay)
                except Exception as exc:
                    last_err = PublicSearchProviderError(
                        "unexpected_error",
                        f"Unexpected provider failure: {type(exc).__name__}",
                        retryable=False,
                    )
                    self._breaker.record_failure()
                    break

        if raw_out is None:
            self._metrics.unavailable_count += 1
            logger.warning(
                "public_info.unavailable correlation_id=%s code=%s",
                corr,
                last_err.code if last_err else "budget_exhausted",
            )
            return PublicInformationSearchResult(
                answer=_localized_text("unavailable_provider", locale),
                checked_at=checked_at,
                checked_at_display=checked_display,
                jurisdiction=prepared.sanitized_input.jurisdiction,
                resolved_date_ist=prepared.resolved_date_ist,
                result_state="unavailable",
                verification_label="unverified",
                verification_summary=verification_summary_text("unverified", locale),
                next_actions=_build_next_actions(
                    journey_type=prepared.journey_type,
                    locale=locale,
                    has_personal_component=prepared.has_personal_component,
                    fallback_portal=True,
                ),
                journey_type=prepared.journey_type,
                mixed_personal_notice=mixed_notice,
                fallback_to_official_portal=True,
                correlation_id=corr,
            )

        # Rank sources & verify grounding (Modules 05 & 06)
        sources, url_to_id = rank_and_verify_sources(
            raw_out.sources, allowed_hosts=self._allowed_hosts
        )
        claims, overall_label = verify_and_build_claims(raw_out.claims, sources, url_to_id)

        # Missing grounding or empty verifiable sources => refuse unverified claims as official
        has_verifiable_sources = bool(sources) and raw_out.has_grounding_metadata
        has_official_confirmation = any(s.verified_official for s in sources)

        if not has_verifiable_sources or not claims:
            self._metrics.insufficient_evidence_count += 1
            ans = (
                _localized_text("rumour_unverified", locale)
                if prepared.journey_type == "rumour_verification"
                else _localized_text("insufficient_evidence", locale)
            )
            return PublicInformationSearchResult(
                answer=ans,
                checked_at=checked_at,
                checked_at_display=checked_display,
                jurisdiction=prepared.sanitized_input.jurisdiction,
                resolved_date_ist=prepared.resolved_date_ist,
                claims=[],
                sources=[],
                next_actions=_build_next_actions(
                    journey_type=prepared.journey_type,
                    locale=locale,
                    has_personal_component=prepared.has_personal_component,
                    fallback_portal=True,
                ),
                result_state="insufficient_evidence",
                verification_label="unverified",
                verification_summary=verification_summary_text("unverified", locale),
                search_attribution=build_safe_search_attribution(
                    web_search_queries=raw_out.web_search_queries
                    or [prepared.sanitized_input.sanitized_query_text]
                ),
                journey_type=prepared.journey_type,
                mixed_personal_notice=mixed_notice,
                fallback_to_official_portal=True,
                correlation_id=corr,
            )

        # Rumour with only social/tier-5 or non-official references stays insufficient_evidence
        if prepared.journey_type == "rumour_verification" and not has_official_confirmation:
            self._metrics.insufficient_evidence_count += 1
            v_label: VerificationStatus = (
                "news_reported" if overall_label == "news_reported" else "unverified"
            )
            return PublicInformationSearchResult(
                answer=_localized_text("rumour_unverified", locale),
                checked_at=checked_at,
                checked_at_display=checked_display,
                jurisdiction=prepared.sanitized_input.jurisdiction,
                resolved_date_ist=prepared.resolved_date_ist,
                claims=claims,
                sources=sources,
                next_actions=_build_next_actions(
                    journey_type=prepared.journey_type,
                    locale=locale,
                    has_personal_component=prepared.has_personal_component,
                    fallback_portal=True,
                ),
                result_state="insufficient_evidence",
                verification_label=v_label,
                verification_summary=verification_summary_text(v_label, locale),
                search_attribution=build_safe_search_attribution(
                    web_search_queries=raw_out.web_search_queries
                    or [prepared.sanitized_input.sanitized_query_text]
                ),
                disclaimer=_localized_text("rumour_confirmed_false_warning", locale),
                journey_type=prepared.journey_type,
                mixed_personal_notice=mixed_notice,
                fallback_to_official_portal=True,
                correlation_id=corr,
            )

        attribution = build_safe_search_attribution(
            web_search_queries=raw_out.web_search_queries
            or [prepared.sanitized_input.sanitized_query_text]
        )
        if attribution and raw_out.search_suggestions:
            attribution = attribution.model_copy(
                update={"suggestions": raw_out.search_suggestions[:5]}
            )
        elif raw_out.search_suggestions:
            attribution = build_safe_search_attribution(
                web_search_queries=[s.label for s in raw_out.search_suggestions]
            )
        elif not attribution and sources:
            fallback_q = prepared.sanitized_input.sanitized_query_text
            attribution = build_safe_search_attribution(web_search_queries=[fallback_q])
            if attribution and not attribution.suggestions:
                attribution = attribution.model_copy(
                    update={
                        "suggestions": [
                            SearchSuggestionChip(
                                label=fallback_q,
                                search_url=f"https://www.google.com/search?q={quote_plus(fallback_q)}",
                            )
                        ]
                    }
                )

        disclaimer = None
        if prepared.journey_type == "service_outage_notice":
            disclaimer = _localized_text("outage_draft_disclaimer", locale)
        elif raw_out.url_context_failures:
            disclaimer = (
                "Some linked official files could not be read automatically; open the numbered "
                "official source link directly to view the full notice."
            )

        self._metrics.answered_count += 1
        logger.info(
            "public_info.answered correlation_id=%s journey=%s tier=%s sources=%s",
            corr,
            prepared.journey_type,
            overall_label,
            len(sources),
        )
        return PublicInformationSearchResult(
            answer=raw_out.answer_text,
            checked_at=checked_at,
            checked_at_display=checked_display,
            jurisdiction=prepared.sanitized_input.jurisdiction,
            resolved_date_ist=prepared.resolved_date_ist,
            claims=claims,
            sources=sources,
            next_actions=_build_next_actions(
                journey_type=prepared.journey_type,
                locale=locale,
                has_personal_component=prepared.has_personal_component,
                fallback_portal=False,
            ),
            result_state="answered",
            verification_label=overall_label,
            verification_summary=verification_summary_text(overall_label, locale),
            checklist_items=raw_out.checklist_items[:10],
            search_attribution=attribution,
            disclaimer=disclaimer,
            journey_type=prepared.journey_type,
            mixed_personal_notice=mixed_notice,
            fallback_to_official_portal=False,
            correlation_id=corr,
        )
