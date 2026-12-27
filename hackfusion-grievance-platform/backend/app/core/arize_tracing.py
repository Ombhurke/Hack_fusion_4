"""Fail-open, PII-redacted Arize AX tracing via `arize-otel` + OpenInference.

Follows https://arize.com/docs/PROMPT.md:
- Uses `arize.otel.register(..., set_global_tracer_provider=False)` so Arize AX runs
  peacefully alongside Langfuse's OpenTelemetry TracerProvider without overwriting it.
- Attaches `GoogleGenAIInstrumentor` on the Arize TracerProvider for `google-genai` calls
  (e.g., `public_info/provider.py`).
- Emits manual OpenInference spans (`AGENT`, `LLM`, `TOOL`, `EMBEDDING`, `CHAIN`, ...)
  with explicit `StatusCode.OK` / `StatusCode.ERROR` status and redacted `input.value` /
  `output.value`.
"""

from __future__ import annotations

import json
import logging
import threading
from collections.abc import Mapping
from contextvars import ContextVar
from typing import Any

from app.core.config import Settings, get_settings

logger = logging.getLogger("loksuno.observability.arize")

_provider_lock = threading.Lock()
_cached_provider: Any | None = None
_provider_signature: tuple[str, str, str, str] | None = None
_genai_instrumented = False

_span_stack: ContextVar[tuple[tuple[Any, Any], ...]] = ContextVar(
    "loksuno_arize_span_stack", default=()
)
_active_attrs: ContextVar[dict[str, Any] | None] = ContextVar(
    "loksuno_arize_active_attrs", default=None
)

_KIND_MAP = {
    "agent": "AGENT",
    "generation": "LLM",
    "tool": "TOOL",
    "embedding": "EMBEDDING",
    "chain": "CHAIN",
    "retriever": "RETRIEVER",
    "evaluator": "EVALUATOR",
    "guardrail": "GUARDRAIL",
    "span": "CHAIN",
}


def _resolve_arize_config(settings: Settings | None = None) -> tuple[bool, str, str, str, str]:
    cfg = settings if settings is not None else get_settings()
    space_id = (getattr(cfg, "arize_space_id", None) or "").strip()
    api_key = (getattr(cfg, "arize_api_key", None) or "").strip()
    project_name = (
        getattr(cfg, "arize_project_name", None) or "loksuno-grievance-platform"
    ).strip() or "loksuno-grievance-platform"
    endpoint = (getattr(cfg, "arize_endpoint", None) or "").strip()
    explicit_enabled = getattr(cfg, "arize_enabled", None)
    if explicit_enabled is False:
        return False, space_id, api_key, project_name, endpoint
    if explicit_enabled is None and (cfg.app_env or "").strip().lower() == "test":
        return False, space_id, api_key, project_name, endpoint
    return bool(space_id and api_key), space_id, api_key, project_name, endpoint


def get_arize_tracer_provider(settings: Settings | None = None) -> Any | None:
    """Return lazily initialized Arize AX TracerProvider or None when disabled."""
    global _cached_provider, _provider_signature, _genai_instrumented
    enabled, space_id, api_key, project_name, endpoint = _resolve_arize_config(settings)
    if not enabled:
        return None
    sig = (space_id, api_key, project_name, endpoint)
    with _provider_lock:
        if _cached_provider is not None and _provider_signature == sig:
            return _cached_provider
        try:
            from arize.otel import register

            reg_kwargs: dict[str, Any] = {
                "space_id": space_id,
                "api_key": api_key,
                "project_name": project_name,
                "batch": True,
                "set_global_tracer_provider": False,
                "auto_instrument": False,
                "verbose": False,
            }
            if endpoint:
                reg_kwargs["endpoint"] = endpoint
            tp = register(**reg_kwargs)

            if not _genai_instrumented:
                try:
                    from openinference.instrumentation.google_genai import GoogleGenAIInstrumentor

                    GoogleGenAIInstrumentor().instrument(tracer_provider=tp)
                    _genai_instrumented = True
                except Exception as exc:
                    logger.debug("GoogleGenAIInstrumentor skipped: %s", exc)

            _cached_provider = tp
            _provider_signature = sig
            logger.info("Arize AX tracing initialized (project=%s).", project_name)
            return tp
        except Exception as exc:
            logger.warning("Arize AX initialization failed; continuing without it: %s", exc)
            _cached_provider = None
            _provider_signature = None
            return None


def reset_arize_for_tests() -> None:
    global _cached_provider, _provider_signature
    with _provider_lock:
        _cached_provider = None
        _provider_signature = None


def _safe_json(value: Any) -> str:
    if isinstance(value, str):
        return value
    try:
        return json.dumps(value, ensure_ascii=False, default=str)
    except Exception:
        return str(value)


def _apply_attributes(
    span: Any,
    *,
    as_type: str | None = None,
    safe_input: Any | None = None,
    safe_output: Any | None = None,
    safe_metadata: Mapping[str, Any] | None = None,
    model: str | None = None,
    provider: str | None = None,
    usage_details: dict[str, int] | None = None,
    session_id: str | None = None,
    user_id: str | None = None,
    tags: list[str] | None = None,
) -> None:
    from openinference.semconv.trace import OpenInferenceSpanKindValues, SpanAttributes

    if as_type is not None:
        kind_name = _KIND_MAP.get(as_type, "CHAIN")
        kind_val = getattr(OpenInferenceSpanKindValues, kind_name).value
        span.set_attribute(SpanAttributes.OPENINFERENCE_SPAN_KIND, kind_val)
    if safe_input is not None:
        span.set_attribute(SpanAttributes.INPUT_VALUE, _safe_json(safe_input))
    if safe_output is not None:
        span.set_attribute(SpanAttributes.OUTPUT_VALUE, _safe_json(safe_output))
    if model:
        span.set_attribute(SpanAttributes.LLM_MODEL_NAME, str(model))
    if provider:
        span.set_attribute(SpanAttributes.LLM_PROVIDER, str(provider))
    if usage_details:
        if "input" in usage_details:
            span.set_attribute(SpanAttributes.LLM_TOKEN_COUNT_PROMPT, int(usage_details["input"]))
        if "output" in usage_details:
            span.set_attribute(
                SpanAttributes.LLM_TOKEN_COUNT_COMPLETION, int(usage_details["output"])
            )
        if "total" in usage_details:
            span.set_attribute(SpanAttributes.LLM_TOKEN_COUNT_TOTAL, int(usage_details["total"]))
    if session_id:
        span.set_attribute(SpanAttributes.SESSION_ID, str(session_id))
    if user_id:
        span.set_attribute(SpanAttributes.USER_ID, str(user_id))
    if tags:
        span.set_attribute(SpanAttributes.TAG_TAGS, [str(t) for t in tags[:10]])
    if safe_metadata is not None:
        span.set_attribute(SpanAttributes.METADATA, _safe_json(dict(safe_metadata)))


class ArizeSpanHandle:
    """Lightweight handle for updating and closing an OpenInference span."""

    def __init__(self, span: Any, ctx_token: Any | None, stack_token: Any | None) -> None:
        self._span = span
        self._ctx_token = ctx_token
        self._stack_token = stack_token
        self._failed = False

    def update(
        self,
        *,
        safe_input: Any | None = None,
        safe_output: Any | None = None,
        safe_metadata: Mapping[str, Any] | None = None,
        model: str | None = None,
        provider: str | None = None,
        usage_details: dict[str, int] | None = None,
        level: str | None = None,
        status_message: str | None = None,
    ) -> None:
        try:
            _apply_attributes(
                self._span,
                safe_input=safe_input,
                safe_output=safe_output,
                safe_metadata=safe_metadata,
                model=model,
                provider=provider,
                usage_details=usage_details,
            )
            if level == "ERROR":
                from opentelemetry.trace import Status, StatusCode

                self._failed = True
                self._span.set_status(Status(StatusCode.ERROR, status_message or "error"))
        except Exception as exc:
            logger.debug("Arize span update skipped: %s", exc)

    def mark_error(self, exc: BaseException, message: str) -> None:
        try:
            from opentelemetry.trace import Status, StatusCode

            self._failed = True
            self._span.record_exception(exc)
            self._span.set_status(Status(StatusCode.ERROR, message[:300]))
        except Exception:
            pass

    def finish(self) -> None:
        try:
            from opentelemetry.trace import Status, StatusCode

            if not self._failed:
                self._span.set_status(Status(StatusCode.OK))
            self._span.end()
        except Exception as exc:
            logger.debug("Arize span finish skipped: %s", exc)
        finally:
            if self._stack_token is not None:
                _span_stack.reset(self._stack_token)
            if self._ctx_token is not None:
                try:
                    from opentelemetry import context as otel_context

                    otel_context.detach(self._ctx_token)
                except Exception:
                    pass


def start_arize_span(
    *,
    name: str,
    as_type: str = "span",
    safe_input: Any | None = None,
    safe_output: Any | None = None,
    safe_metadata: Mapping[str, Any] | None = None,
    model: str | None = None,
    model_parameters: dict[str, Any] | None = None,
    usage_details: dict[str, int] | None = None,
    settings: Settings | None = None,
) -> ArizeSpanHandle | None:
    """Start a nested OpenInference span on the Arize TracerProvider."""
    tp = get_arize_tracer_provider(settings)
    if tp is None:
        return None
    try:
        from opentelemetry import context as otel_context
        from opentelemetry import trace as otel_trace

        tracer = tp.get_tracer("loksuno.observability.arize")
        stack = _span_stack.get()
        parent_ctx = otel_trace.set_span_in_context(stack[-1][0]) if stack else None
        span = tracer.start_span(name=name, context=parent_ctx)
        ctx = otel_trace.set_span_in_context(span, parent_ctx)
        ctx_token = otel_context.attach(ctx)
        stack_token = _span_stack.set((*stack, (span, ctx_token)))

        attrs = _active_attrs.get() or {}
        provider = None
        if isinstance(model_parameters, Mapping) and model_parameters.get("provider"):
            provider = str(model_parameters["provider"])
        elif isinstance(safe_metadata, Mapping) and safe_metadata.get("provider"):
            provider = str(safe_metadata["provider"])
        merged_meta: dict[str, Any] = dict(attrs.get("metadata") or {})
        if isinstance(safe_metadata, Mapping):
            merged_meta.update(safe_metadata)

        _apply_attributes(
            span,
            as_type=as_type,
            safe_input=safe_input,
            safe_output=safe_output,
            safe_metadata=merged_meta or None,
            model=model,
            provider=provider,
            usage_details=usage_details,
            session_id=attrs.get("session_id"),
            user_id=attrs.get("user_id"),
            tags=attrs.get("tags"),
        )
        return ArizeSpanHandle(span, ctx_token, stack_token)
    except Exception as exc:
        logger.debug("Arize span start skipped (%s): %s", name, exc)
        return None


def push_arize_attributes(
    *,
    user_id: str | None = None,
    session_id: str | None = None,
    tags: list[str] | None = None,
    metadata: Mapping[str, Any] | None = None,
    settings: Settings | None = None,
) -> Any | None:
    """Propagate trace attributes to the current Arize span and any nested children."""
    if get_arize_tracer_provider(settings) is None:
        return None
    cur = dict(_active_attrs.get() or {})
    if user_id:
        cur["user_id"] = user_id
    if session_id:
        cur["session_id"] = session_id
    if tags:
        cur["tags"] = list(tags)
    if metadata:
        merged = dict(cur.get("metadata") or {})
        merged.update(metadata)
        cur["metadata"] = merged
    token = _active_attrs.set(cur)

    # Also stamp onto the immediately active parent span if already opened.
    stack = _span_stack.get()
    if stack:
        try:
            _apply_attributes(
                stack[-1][0],
                session_id=session_id,
                user_id=user_id,
                tags=tags,
                safe_metadata=cur.get("metadata") or None,
            )
        except Exception:
            pass
    return token


def pop_arize_attributes(token: Any | None) -> None:
    if token is not None:
        _active_attrs.reset(token)


def flush_arize() -> None:
    with _provider_lock:
        tp = _cached_provider
    if tp is None:
        return
    try:
        tp.force_flush(timeout_millis=10000)
    except Exception as exc:
        logger.warning("Arize AX flush failed: %s", exc)


def shutdown_arize() -> None:
    global _cached_provider, _provider_signature
    with _provider_lock:
        tp = _cached_provider
        _cached_provider = None
        _provider_signature = None
    if tp is None:
        return
    try:
        tp.force_flush(timeout_millis=10000)
        tp.shutdown()
    except Exception as exc:
        logger.warning("Arize AX shutdown failed: %s", exc)
