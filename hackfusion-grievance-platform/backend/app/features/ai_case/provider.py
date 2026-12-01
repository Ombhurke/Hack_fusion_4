"""B01: B-owned LLM provider adapter with timeout, retry, and deterministic fallback."""

from __future__ import annotations

import json
import time
from dataclasses import dataclass
from typing import Any, Protocol

import httpx

from app.core.config import Settings


@dataclass(frozen=True)
class ProviderCompletionResult:
    content: str
    model_version: str
    used_fallback: bool
    latency_ms: int
    attempts: int


class CaseLLMTransport(Protocol):
    """Protocol for injectable LLM HTTP/SDK transports (real or test)."""

    def complete(self, system_prompt: str, user_payload: str, timeout_seconds: float) -> str: ...


class CaseProviderAdapter:
    """B-owned model adapter supporting Gemini/OpenAI HTTP APIs and deterministic fallback."""

    def __init__(
        self,
        settings: Settings,
        transport: CaseLLMTransport | None = None,
    ) -> None:
        self._settings = settings
        self._transport = transport

    @property
    def is_live_configured(self) -> bool:
        return bool(
            self._transport is not None
            or (self._settings.llm_provider.strip() and self._settings.llm_api_key)
        )

    def complete_json(
        self,
        system_prompt: str,
        user_payload: dict[str, Any],
        fallback_factory: Any,
    ) -> ProviderCompletionResult:
        """Execute a structured JSON completion with bounded retries and fallback."""
        start = time.perf_counter()
        max_attempts = max(1, self._settings.llm_max_retries + 1)
        payload_str = json.dumps(user_payload, ensure_ascii=False, default=str)

        if not self.is_live_configured:
            fallback_data = fallback_factory()
            latency_ms = max(1, int((time.perf_counter() - start) * 1000))
            return ProviderCompletionResult(
                content=json.dumps(fallback_data, ensure_ascii=False, default=str),
                model_version="deterministic-fallback-v1",
                used_fallback=True,
                latency_ms=latency_ms,
                attempts=1,
            )

        last_error: Exception | None = None
        for attempt in range(1, max_attempts + 1):
            try:
                if self._transport is not None:
                    raw = self._transport.complete(
                        system_prompt=system_prompt,
                        user_payload=payload_str,
                        timeout_seconds=self._settings.llm_timeout_seconds,
                    )
                else:
                    raw = self._call_configured_provider(system_prompt, payload_str)
                latency_ms = max(1, int((time.perf_counter() - start) * 1000))
                return ProviderCompletionResult(
                    content=raw,
                    model_version=self._settings.llm_model or "configured-llm",
                    used_fallback=False,
                    latency_ms=latency_ms,
                    attempts=attempt,
                )
            except (httpx.HTTPError, TimeoutError, ValueError, RuntimeError) as exc:
                last_error = exc
                if attempt < max_attempts:
                    time.sleep(min(0.05 * attempt, 0.2))

        _ = last_error
        fallback_data = fallback_factory()
        latency_ms = max(1, int((time.perf_counter() - start) * 1000))
        return ProviderCompletionResult(
            content=json.dumps(fallback_data, ensure_ascii=False, default=str),
            model_version="deterministic-fallback-v1",
            used_fallback=True,
            latency_ms=latency_ms,
            attempts=max_attempts,
        )

    def _call_configured_provider(self, system_prompt: str, payload_str: str) -> str:
        provider = self._settings.llm_provider.strip().lower()
        api_key = self._settings.llm_api_key or ""
        model = self._settings.llm_model or "gemini-2.5-flash"
        timeout = self._settings.llm_timeout_seconds

        if provider == "gemini":
            url = (
                f"https://generativelanguage.googleapis.com/v1beta/models/"
                f"{model}:generateContent?key={api_key}"
            )
            resp = httpx.post(
                url,
                json={
                    "systemInstruction": {"parts": [{"text": system_prompt}]},
                    "contents": [{"role": "user", "parts": [{"text": payload_str}]}],
                    "generationConfig": {"responseMimeType": "application/json"},
                },
                timeout=timeout,
            )
            resp.raise_for_status()
            data = resp.json()
            return data["candidates"][0]["content"]["parts"][0]["text"]

        if provider == "openai":
            resp = httpx.post(
                "https://api.openai.com/v1/chat/completions",
                headers={"Authorization": f"Bearer {api_key}"},
                json={
                    "model": model,
                    "response_format": {"type": "json_object"},
                    "messages": [
                        {"role": "system", "content": system_prompt},
                        {"role": "user", "content": payload_str},
                    ],
                },
                timeout=timeout,
            )
            resp.raise_for_status()
            data = resp.json()
            return data["choices"][0]["message"]["content"]

        raise ValueError(f"Unsupported LLM_PROVIDER: {provider}")
