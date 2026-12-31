"""Reliability bounds, HTTP router RBAC/conflict/rollback, and native SDK mock tests."""

from __future__ import annotations

import uuid
from types import SimpleNamespace
from unittest.mock import patch

from fastapi import FastAPI
from fastapi.testclient import TestClient

from app.core.auth import AuthenticatedCitizen, get_current_citizen
from app.features.ai_support.config import AiSupportSettings, get_ai_support_settings
from app.features.ai_support.memory import BoundedMemoryManager
from app.features.ai_support.orchestrator import CitizenSupportOrchestrator, SupportRateLimiter
from app.features.ai_support.provider import (
    FakeSupportProvider,
    ProposedToolCall,
    SupportLLMResponse,
)
from app.features.ai_support.schemas import (
    CreateSupportSessionRequest,
    SendSupportMessageRequest,
)
from app.features.ai_support.session_manager import (
    InMemorySupportSessionRepository,
    SupportSessionManager,
)
from app.features.ai_support.telemetry import InMemoryTelemetryEmitter
from app.features.ai_support.tool_registry import SupportToolRegistry
from app.features.public_info.authority_ranking import RawClaimCandidate, RawSourceCandidate
from app.features.public_info.dependencies import (
    get_policy_monitor_repository,
    get_public_information_service,
)
from app.features.public_info.policy_monitor import (
    FakePolicyFetcher,
    FetchedSourcePayload,
    InMemoryPolicyMonitorRepository,
    PolicyMonitorService,
)
from app.features.public_info.provider import (
    FakePublicSearchProvider,
    GoogleGenAIPublicSearchProvider,
    PublicSearchProviderError,
    RawProviderSearchOutput,
)
from app.features.public_info.router import router as public_info_router
from app.features.public_info.schemas import PublicInformationSearchInput
from app.features.public_info.service import PublicInformationService


def _settings(**overrides: object) -> AiSupportSettings:
    defaults: dict[str, object] = {
        "provider": "unconfigured",
        "model": "unconfigured",
        "api_key": "",
        "public_information_lookup_enabled": True,
        "policy_monitoring_enabled": True,
        "policy_publication_enabled": True,
        "policy_notifications_enabled": True,
        "public_info_reviewer_user_ids": "00000000-0000-0000-0000-000000000099",
    }
    defaults.update(overrides)
    return AiSupportSettings(**defaults)


def test_max_two_provider_requests_per_turn_in_langgraph_runner() -> None:
    import asyncio

    async def _run() -> None:
        fake_pub_provider = FakePublicSearchProvider(
            responses=[
                RawProviderSearchOutput(
                    answer_text="Confirmed notice A.",
                    sources=[
                        RawSourceCandidate(
                            title="GR Portal",
                            url="https://gr.maharashtra.gov.in/a.pdf",
                        )
                    ],
                    claims=[
                        RawClaimCandidate(
                            statement="Notice A active.",
                            status="effective",
                            source_urls=("https://gr.maharashtra.gov.in/a.pdf",),
                        )
                    ],
                    has_grounding_metadata=True,
                ),
                RawProviderSearchOutput(
                    answer_text="Confirmed notice B.",
                    sources=[
                        RawSourceCandidate(
                            title="Nanded Portal",
                            url="https://nanded.gov.in/b.pdf",
                        )
                    ],
                    claims=[
                        RawClaimCandidate(
                            statement="Notice B active.",
                            status="effective",
                            source_urls=("https://nanded.gov.in/b.pdf",),
                        )
                    ],
                    has_grounding_metadata=True,
                ),
            ]
        )
        pub_service = PublicInformationService(settings=_settings(), provider=fake_pub_provider)
        registry = SupportToolRegistry(public_info_service=pub_service)
        fake_llm = FakeSupportProvider(
            responder=lambda _req: SupportLLMResponse(
                intent="support.public_information",
                confidence_band="high",
                clarification_needed=False,
                reply="Checked.",
                language="en",
                proposed_tool_calls=[
                    ProposedToolCall(
                        call_id="c1",
                        tool_name="public_information_search",
                        arguments={"topic": "Water schedule Nanded"},
                    ),
                    ProposedToolCall(
                        call_id="c2",
                        tool_name="public_information_search",
                        arguments={"topic": "Property tax deadline Nanded"},
                    ),
                    ProposedToolCall(
                        call_id="c3",
                        tool_name="public_information_search",
                        arguments={"topic": "Ladki Bahin GR"},
                    ),
                ],
            )
        )
        session_mgr = SupportSessionManager(InMemorySupportSessionRepository(), _settings())
        orch = CitizenSupportOrchestrator(
            settings=_settings(max_tool_calls_per_turn=5, public_info_max_requests_per_turn=2),
            session_manager=session_mgr,
            memory_manager=BoundedMemoryManager(),
            provider=fake_llm,
            tool_registry=registry,
            telemetry=InMemoryTelemetryEmitter(),
            rate_limiter=SupportRateLimiter(max_requests=20, window_seconds=60),
        )
        created = session_mgr.create_session(
            CreateSupportSessionRequest(preferred_language="en"), citizen=None
        )
        reply = await orch.handle_message(
            created.session_id,
            SendSupportMessageRequest(content="Check water, tax, and Ladki Bahin rules in Nanded"),
            citizen=None,
            anon_token=created.anonymous_session_token,
        )
        assert len(fake_pub_provider.captured_queries) == 2
        assert (
            sum(1 for t in reply.tool_executions if t.tool_name == "public_information_search")
            == 2
        )

    asyncio.run(_run())


def test_retry_after_and_per_user_rate_limit_bounds() -> None:
    import asyncio

    async def _run() -> None:
        # Retry-After > remaining budget skips wait and returns unavailable immediately
        slow_retry = FakePublicSearchProvider(
            responses=[
                PublicSearchProviderError(
                    "rate_limited",
                    "429",
                    retryable=True,
                    retry_after_seconds=25.0,
                )
            ]
        )
        svc_skip = PublicInformationService(
            settings=_settings(public_info_timeout_seconds=2.0),
            provider=slow_retry,
        )
        r_skip = await svc_skip.lookup(raw_query="Maharashtra GR today", actor_key="user-a")
        assert r_skip.result_state == "unavailable"
        assert len(slow_retry.captured_queries) == 1

        # Transient error with small retry succeeds on attempt 2
        flaky_then_ok = FakePublicSearchProvider(
            responses=[
                PublicSearchProviderError("provider_error", "503", retryable=True),
                RawProviderSearchOutput(
                    answer_text="Confirmed after retry.",
                    sources=[
                        RawSourceCandidate(
                            title="MH GR",
                            url="https://gr.maharashtra.gov.in/rule.pdf",
                        )
                    ],
                    claims=[
                        RawClaimCandidate(
                            statement="GR rule active.",
                            status="effective",
                            source_urls=("https://gr.maharashtra.gov.in/rule.pdf",),
                        )
                    ],
                    has_grounding_metadata=True,
                ),
            ]
        )
        svc_retry = PublicInformationService(
            settings=_settings(public_info_rate_limit_per_user_per_minute=2),
            provider=flaky_then_ok,
        )
        r_ok = await svc_retry.lookup(raw_query="Maharashtra GR rule", actor_key="user-b")
        assert r_ok.result_state == "answered"

        # Exceeding per-user rate limit blocks without invoking provider
        await svc_retry.lookup(raw_query="Maharashtra GR rule", actor_key="user-b")
        r_limited = await svc_retry.lookup(raw_query="Maharashtra GR rule", actor_key="user-b")
        assert r_limited.result_state == "unavailable"
        assert svc_retry.metrics_snapshot().rate_limited_count == 1

    asyncio.run(_run())


def test_native_google_genai_provider_uses_google_search_and_url_context_mocks() -> None:
    import asyncio

    captured_calls: list[dict[str, object]] = []

    class _FakeModels:
        def generate_content(self, *, model: str, contents: str, config: object) -> object:
            captured_calls.append({"model": model, "contents": contents, "config": config})
            return SimpleNamespace(
                text=(
                    '{"answer_text": "Official notice verified.", '
                    '"claims": [{"statement": "Deadline 31 Dec 2026.", "status": "effective"}]}'
                ),
                candidates=[
                    SimpleNamespace(
                        grounding_metadata=SimpleNamespace(
                            web_search_queries=["Maharashtra property tax GR"],
                            grounding_chunks=[
                                SimpleNamespace(
                                    web=SimpleNamespace(
                                        title="Maharashtra GR",
                                        uri="https://gr.maharashtra.gov.in/tax.pdf",
                                    )
                                )
                            ],
                        ),
                        url_context_metadata=None,
                    )
                ],
            )

    class _FakeClient:
        def __init__(self, *, api_key: str) -> None:
            self.api_key = api_key
            self.models = _FakeModels()

    async def _run() -> None:
        provider = GoogleGenAIPublicSearchProvider(
            api_key="test-fake-key", model="gemini-2.5-flash"
        )
        q = PublicInformationSearchInput(
            topic="Property tax deadline",
            jurisdiction="Nanded, Maharashtra",
            locale="en",
            resolved_date_ist="2026-12-24",
            include_url_context=True,
            url_targets=["https://gr.maharashtra.gov.in/tax.pdf"],
            sanitized_query_text="Property tax deadline Nanded, Maharashtra",
        )
        with patch("app.features.public_info.provider.genai.Client", _FakeClient):
            out = await provider.search(q, timeout_seconds=5.0, correlation_id="tr_sdk_1")
        assert len(captured_calls) == 1
        assert out.has_grounding_metadata is True
        assert out.sources[0].url == "https://gr.maharashtra.gov.in/tax.pdf"

    asyncio.run(_run())


def test_http_router_rbac_conflict_and_rollback() -> None:
    import asyncio

    repo = InMemoryPolicyMonitorRepository()
    fetcher = FakePolicyFetcher()
    cfg = _settings()
    monitor = PolicyMonitorService(repo=repo, fetcher=fetcher, settings=cfg)
    fetcher.set_payload(
        "mh-gr-portal",
        FetchedSourcePayload(
            status_code=200,
            text_body="<p>New Maharashtra Citizen Charter GR 2026-12-24.</p>",
        ),
    )
    poll_res = asyncio.run(monitor.poll_source("mh-gr-portal"))
    review_id = poll_res["review_id"]

    reviewer_actor = AuthenticatedCitizen(
        user_id=uuid.UUID("00000000-0000-0000-0000-000000000099"),
        email="reviewer@loksuno.gov.in",
    )
    citizen_actor = AuthenticatedCitizen(
        user_id=uuid.UUID("00000000-0000-0000-0000-000000000222"),
        email="citizen@example.com",
    )
    current_actor: list[AuthenticatedCitizen] = [citizen_actor]

    app = FastAPI()
    app.include_router(public_info_router, prefix="/api/v1")
    app.dependency_overrides[get_ai_support_settings] = lambda: cfg
    app.dependency_overrides[get_policy_monitor_repository] = lambda: repo
    app.dependency_overrides[get_public_information_service] = lambda: PublicInformationService(
        settings=cfg
    )
    app.dependency_overrides[get_current_citizen] = lambda: current_actor[0]

    client = TestClient(app)

    # Non-reviewer forbidden
    r_forbidden = client.get("/api/v1/public-info/policy-monitor/reviews")
    assert r_forbidden.status_code == 403

    # Authorized reviewer succeeds, rejects stale version (409), approves, then rolls back
    current_actor[0] = reviewer_actor
    r_list = client.get("/api/v1/public-info/policy-monitor/reviews")
    assert r_list.status_code == 200
    assert len(r_list.json()) == 1

    r_stale = client.post(
        f"/api/v1/public-info/policy-monitor/reviews/{review_id}/decision",
        json={"decision": "approved", "expected_version": 5},
    )
    assert r_stale.status_code == 409

    r_ok = client.post(
        f"/api/v1/public-info/policy-monitor/reviews/{review_id}/decision",
        json={"decision": "approved", "expected_version": 1},
    )
    assert r_ok.status_code == 200
    assert r_ok.json()["publish_state"] == "published"

    r_rb = client.post(
        f"/api/v1/public-info/policy-monitor/reviews/{review_id}/rollback",
        json={"reason": "Verify drill rollback"},
    )
    assert r_rb.status_code == 200
    assert r_rb.json()["rolled_back_version"] == 1
