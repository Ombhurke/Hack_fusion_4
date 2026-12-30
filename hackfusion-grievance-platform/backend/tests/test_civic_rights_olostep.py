"""Tests for Olostep-backed Civic Rights & Laws lookup in Sahayak AI."""

from __future__ import annotations

import asyncio
import json

import httpx
import pytest
from fastapi.testclient import TestClient

from app.features.ai_support.civic_rights import (
    CivicRightsRequest,
    _select_profile,
    build_safe_rights_query,
    clear_civic_rights_cache,
    lookup_civic_rights,
)
from app.features.ai_support.config import AiSupportSettings
from app.features.ai_support.intent import is_tool_allowed_for_intent
from app.features.ai_support.tool_registry import SupportToolRegistry
from app.features.public_info.olostep_source import OlostepClient
from app.main import create_app


@pytest.fixture(autouse=True)
def _clean_cache() -> None:
    clear_civic_rights_cache()


def test_privacy_query_strips_pii_before_olostep() -> None:
    req = CivicRightsRequest(
        title="Pothole complaint LS-2026-AB12",
        description="My phone is 9876543210, email test@example.com, Aadhaar 1234 5678 9012.",
        category_id="C001",
        category_name="Roads and Infrastructure",
        subcategory="Potholes / damaged roads",
    )
    profile = _select_profile(req)
    query = build_safe_rights_query(req, profile)
    assert "9876543210" not in query
    assert "test@example.com" not in query
    assert "1234 5678 9012" not in query
    assert "LS-2026-AB12" not in query
    assert "Maharashtra" in query


@pytest.mark.parametrize("locale", ["en", "hi", "mr"])
def test_curated_reference_fallback_all_locales(locale: str) -> None:
    req = CivicRightsRequest(
        title="Pipeline leakage",
        category_id="C003",
        category_name="Water Supply",
        subcategory="Pipeline leakage",
        locale=locale,  # type: ignore[arg-type]
    )
    res = asyncio.run(lookup_civic_rights(req, olostep_client=None, enable_llm=False))
    assert res.locale == locale
    assert res.source_mode == "curated_reference"
    assert res.olostep_invoked is False
    assert len(res.summary_paragraph) > 60
    assert any("Article 21" in law.article_or_section for law in res.laws_cited)
    assert len(res.sources) >= 1


def test_olostep_live_and_cached_and_filters_unofficial_hosts() -> None:
    calls: list[str] = []

    def handler(request: httpx.Request) -> httpx.Response:
        calls.append(request.url.path)
        if request.url.path.endswith("/searches"):
            body = json.loads(request.content.decode("utf-8"))
            assert body.get("zero_data_retention") is True
            assert "indiacode.nic.in" in body.get("include_domains", [])
            return httpx.Response(
                200,
                json={
                    "credits_consumed": 15,
                    "result": {
                        "links": [
                            {
                                "url": "https://evil-spam.example/fake-law",
                                "title": "Unofficial spam",
                            },
                            {
                                "url": "https://www.indiacode.nic.in/handle/123456789/1949",
                                "title": "Maharashtra Municipal Corporations Act, 1949",
                            },
                        ]
                    },
                },
            )
        return httpx.Response(
            200,
            json={
                "credits_consumed": 1,
                "result": {
                    "page_metadata": {"status_code": 200},
                    "markdown_content": "Obligatory duties of the Corporation include maintaining public streets.",
                },
            },
        )

    client = OlostepClient(
        api_key="test-key",
        daily_credit_limit=100,
        transport=httpx.MockTransport(handler),
    )
    req = CivicRightsRequest(
        title="Pothole near bus stand",
        category_id="C001",
        category_name="Roads and Infrastructure",
        subcategory="Potholes / damaged roads",
        locale="en",
    )

    first = asyncio.run(lookup_civic_rights(req, olostep_client=client, enable_llm=False))
    assert first.olostep_invoked is True
    assert first.source_mode == "olostep_live"
    assert len(first.sources) == 1
    assert first.sources[0].domain == "www.indiacode.nic.in"
    assert first.sources[0].fetched_via == "olostep"

    second = asyncio.run(lookup_civic_rights(req, olostep_client=client, enable_llm=False))
    assert second.source_mode == "olostep_cached"
    assert len(calls) == 2  # search + scrape only once


def test_olostep_error_gracefully_falls_back() -> None:
    def failing_handler(_request: httpx.Request) -> httpx.Response:
        return httpx.Response(429, json={"error": "rate_limited"})

    client = OlostepClient(
        api_key="test-key",
        daily_credit_limit=100,
        transport=httpx.MockTransport(failing_handler),
    )
    req = CivicRightsRequest(
        title="Ration shop overcharging",
        category_id="C025",
        category_name="Food and Civil Supplies",
        locale="en",
    )
    res = asyncio.run(lookup_civic_rights(req, olostep_client=client, enable_llm=False))
    assert res.source_mode == "curated_reference"
    assert res.olostep_invoked is False
    assert any("National Food Security Act" in law.act_name for law in res.laws_cited)


def test_tool_registered_and_endpoint_works() -> None:
    registry = SupportToolRegistry()
    assert "lookup_civic_rights" in registry._specs
    assert is_tool_allowed_for_intent("support.submission_guidance", "lookup_civic_rights")
    assert is_tool_allowed_for_intent("support.general_help", "lookup_civic_rights")

    settings = AiSupportSettings(provider="unconfigured", olostep_api_key=None)
    assert settings.civic_rights_olostep_ready is False
    settings_with_key = AiSupportSettings(provider="unconfigured", olostep_api_key="abc123")
    assert settings_with_key.civic_rights_olostep_ready is True

    app = create_app()
    with TestClient(app) as tc:
        resp = tc.post(
            "/api/v1/ai/support/civic-rights",
            json={
                "title": "Blocked drain",
                "category_id": "C008",
                "category_name": "Drainage and Flooding",
                "locale": "mr",
            },
        )
    assert resp.status_code == 200
    data = resp.json()
    assert data["locale"] == "mr"
    assert "summary_paragraph" in data and len(data["summary_paragraph"]) > 40
    assert isinstance(data["laws_cited"], list) and len(data["laws_cited"]) >= 1
