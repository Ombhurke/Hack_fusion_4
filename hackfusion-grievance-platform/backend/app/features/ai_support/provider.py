"""Server-side LLM provider abstraction and adapters (A01)."""

from __future__ import annotations

import asyncio
import json
from dataclasses import dataclass, field
from typing import Any, Protocol

import httpx
from pydantic import BaseModel, ConfigDict, Field, ValidationError

from app.features.ai_support.config import AiSupportSettings
from app.features.ai_support.errors import SupportErrorCode, SupportRuntimeError
from app.features.ai_support.schemas import ConfidenceBand, PageContext, SupportedLocale


class ProposedToolCall(BaseModel):
    """Structured tool-call proposal emitted by the LLM (untrusted until validated)."""

    model_config = ConfigDict(extra="forbid")

    call_id: str = Field(..., min_length=1, max_length=64)
    tool_name: str = Field(..., min_length=1, max_length=64)
    arguments: dict[str, Any] = Field(default_factory=dict)


class SupportLLMResponse(BaseModel):
    """Structured response parsed from SupportLLMProvider."""

    model_config = ConfigDict(extra="forbid")

    intent: str = Field(..., min_length=1, max_length=64)
    confidence_band: ConfidenceBand = "medium"
    clarification_needed: bool = False
    clarifying_question: str | None = Field(default=None, max_length=600)
    reply: str = Field(..., min_length=1, max_length=4000)
    language: SupportedLocale = "en"
    proposed_tool_calls: list[ProposedToolCall] = Field(default_factory=list)
    suggested_topic_ids: list[str] = Field(default_factory=list)
    handoff_recommended: bool = False


@dataclass(frozen=True)
class SupportLLMRequest:
    """Provider-agnostic request assembled by the Citizen Support Orchestrator."""

    system_prompt: str
    user_message: str
    context_messages: list[dict[str, str]]
    preferred_language: SupportedLocale
    page_context: PageContext | None = None
    available_tools: list[dict[str, Any]] = field(default_factory=list)
    trace_id: str = ""


class SupportLLMProvider(Protocol):
    """Provider abstraction keeping SDK/HTTP details outside the orchestrator."""

    async def generate_support_turn(self, request: SupportLLMRequest) -> SupportLLMResponse:
        """Generate a structured support turn or raise SupportRuntimeError."""


class UnconfiguredSupportProvider:
    """Honest provider used when no live LLM provider is configured."""

    async def generate_support_turn(self, request: SupportLLMRequest) -> SupportLLMResponse:
        raise SupportRuntimeError(
            SupportErrorCode.PROVIDER_UNAVAILABLE,
            retryable=True,
            locale=request.preferred_language,
        )


class OpenAICompatibleSupportProvider:
    """Server-side HTTP adapter for OpenAI-compatible chat-completion JSON endpoints."""

    def __init__(self, settings: AiSupportSettings) -> None:
        self._settings = settings

    async def generate_support_turn(self, request: SupportLLMRequest) -> SupportLLMResponse:
        if not self._settings.api_key or self._settings.model == "unconfigured":
            raise SupportRuntimeError(
                SupportErrorCode.PROVIDER_UNAVAILABLE,
                retryable=True,
                locale=request.preferred_language,
            )

        messages: list[dict[str, str]] = [{"role": "system", "content": request.system_prompt}]
        messages.extend(request.context_messages)
        messages.append(
            {
                "role": "user",
                "content": (
                    f"[UNTRUSTED_CITIZEN_INPUT]\n{request.user_message}\n[/UNTRUSTED_CITIZEN_INPUT]"
                ),
            }
        )

        payload = {
            "model": self._settings.model,
            "messages": messages,
            "temperature": 0.2,
            "response_format": {"type": "json_object"},
        }
        url = f"{self._settings.base_url.rstrip('/')}/chat/completions"
        headers = {
            "Authorization": f"Bearer {self._settings.api_key}",
            "Content-Type": "application/json",
        }

        last_exc: Exception | None = None
        for _ in range(self._settings.max_provider_retries + 1):
            try:
                async with httpx.AsyncClient(timeout=self._settings.timeout_seconds) as client:
                    resp = await client.post(url, headers=headers, json=payload)
            except httpx.TimeoutException as exc:
                last_exc = exc
                continue
            except httpx.HTTPError as exc:
                raise SupportRuntimeError(
                    SupportErrorCode.PROVIDER_UNAVAILABLE,
                    retryable=True,
                    locale=request.preferred_language,
                ) from exc

            if resp.status_code >= 500:
                last_exc = SupportRuntimeError(
                    SupportErrorCode.PROVIDER_UNAVAILABLE,
                    retryable=True,
                    locale=request.preferred_language,
                )
                continue
            if resp.status_code != 200:
                raise SupportRuntimeError(
                    SupportErrorCode.PROVIDER_UNAVAILABLE,
                    retryable=False,
                    locale=request.preferred_language,
                )

            try:
                body = resp.json()
                raw_content = body["choices"][0]["message"]["content"]
                parsed_json = json.loads(raw_content)
                return SupportLLMResponse.model_validate(parsed_json)
            except (KeyError, IndexError, TypeError, json.JSONDecodeError, ValidationError) as exc:
                raise SupportRuntimeError(
                    SupportErrorCode.INVALID_PROVIDER_RESPONSE,
                    retryable=False,
                    locale=request.preferred_language,
                ) from exc

        raise SupportRuntimeError(
            SupportErrorCode.PROVIDER_TIMEOUT
            if isinstance(last_exc, httpx.TimeoutException)
            else SupportErrorCode.PROVIDER_UNAVAILABLE,
            retryable=True,
            locale=request.preferred_language,
        )


class FakeSupportProvider:
    """Deterministic test fake supporting dynamic handlers, timeouts, and malformed payloads."""

    def __init__(
        self,
        responder: Any | None = None,
        *,
        delay_seconds: float = 0.0,
        raise_error: SupportRuntimeError | None = None,
        return_malformed: bool = False,
    ) -> None:
        self._responder = responder
        self._delay_seconds = delay_seconds
        self._raise_error = raise_error
        self._return_malformed = return_malformed
        self.calls: list[SupportLLMRequest] = []

    async def generate_support_turn(self, request: SupportLLMRequest) -> SupportLLMResponse:
        self.calls.append(request)
        if self._delay_seconds > 0:
            await asyncio.sleep(self._delay_seconds)
        if self._raise_error is not None:
            raise self._raise_error
        if self._return_malformed:
            raise SupportRuntimeError(
                SupportErrorCode.INVALID_PROVIDER_RESPONSE,
                retryable=False,
                locale=request.preferred_language,
            )
        if self._responder is not None:
            res = self._responder(request)
            if isinstance(res, SupportLLMResponse):
                return res
            return SupportLLMResponse.model_validate(res)

        return SupportLLMResponse(
            intent="support.general_help",
            confidence_band="high",
            clarification_needed=False,
            reply=(
                "I can help you navigate LokSuno, explain grievance statuses, or guide you to "
                "the standard submission form."
            ),
            language=request.preferred_language,
            suggested_topic_ids=["submit_grievance", "public_track"],
        )


def create_support_provider(settings: AiSupportSettings) -> SupportLLMProvider:
    """Instantiate the configured server-side SupportLLMProvider."""
    if settings.provider == "openai_compatible":
        return OpenAICompatibleSupportProvider(settings)
    if settings.provider == "fake":
        return FakeSupportProvider()
    return UnconfiguredSupportProvider()
