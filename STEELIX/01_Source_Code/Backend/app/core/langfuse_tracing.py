"""Centralized, PII-safe Langfuse tracing integration (Langfuse SDK v5 / OTel-native).

Design & safety invariants (AGENTS.md):
- Never sends API keys, bearer tokens, emails, phone numbers, Aadhaar-like IDs,
  high-precision GPS coordinates, base64 image payloads, or model chain-of-thought.
- Registers a client-side `mask` hook AND explicitly redacts `input`, `output`, and
  `metadata` before creating or updating observations.
- Disabled automatically when credentials are absent or `app_env == "test"` (unless
  `LANGFUSE_ENABLED=true` is explicitly set).
- Fails open on any telemetry error so observability never breaks user workflows.
"""

from __future__ import annotations

import hashlib
import logging
import re
import threading
from collections.abc import Iterator, Mapping
from contextlib import contextmanager
from contextvars import ContextVar
from typing import Any, Literal

from app.core.config import Settings, get_settings

logger = logging.getLogger("loksuno.observability.langfuse")

ObservationKind = Literal[
    "span",
    "generation",
    "embedding",
    "agent",
    "tool",
    "chain",
    "retriever",
    "evaluator",
    "guardrail",
]

_EMAIL_RE = re.compile(r"\b[A-Za-z0-9._%+-]+@[A-Za-z0-9.-]+\.[A-Za-z]{2,}\b")
_PHONE_RE = re.compile(r"(?<!\d)(?:\+91[\s-]?)?[6-9]\d{9}(?!\d)")
_LONG_ID_RE = re.compile(r"(?<!\d)\d{12,16}(?!\d)")
_GPS_RE = re.compile(r"[-+]?\d{1,2}\.\d{4,}\s*,\s*[-+]?\d{1,3}\.\d{4,}")
_DATA_URI_RE = re.compile(r"data:[a-zA-Z0-9/+.-]+;base64,[A-Za-z0-9+/=]{16,}")
_SECRET_RE = re.compile(
    r"(?:sk-lf-[A-Za-z0-9_-]{8,}|sk-[A-Za-z0-9_-]{12,}|"
    r"AIza[0-9A-Za-z_-]{12,}|sb_secret_[A-Za-z0-9_-]{8,}|"
    r"Bearer\s+[A-Za-z0-9._-]{12,})",
    re.IGNORECASE,
)

_FORBIDDEN_KEYS = frozenset(
    {
        "raw_prompt",
        "system_prompt",
        "systeminstruction",
        "chain_of_thought",
        "thought",
        "thought_signature",
        "thoughtsignature",
        "secret",
        "api_key",
        "apikey",
        "token",
        "access_token",
        "refresh_token",
        "password",
        "authorization",
        "cookie",
        "citizen_email",
        "citizen_phone",
        "email",
        "phone",
        "phone_number",
        "gps",
        "latitude",
        "longitude",
        "exact_point",
        "private_complaint",
        "grievance_description",
        "inlinedata",
        "inline_data",
        "base64_data",
        "b64_data",
        "image_url",
        "images",
    }
)

_MAX_DEPTH = 6
_MAX_LIST_ITEMS = 25
_MAX_DICT_ITEMS = 40
_MAX_STR_LEN = 1200

_client_lock = threading.Lock()
_cached_client: Any | None = None
_client_signature: tuple[str, str, str, str, str] | None = None
_generation_active: ContextVar[bool] = ContextVar("loksuno_langfuse_gen_active", default=False)


class _NoopObservation:
    """Zero-overhead fallback observation when all tracing backends are inactive."""

    trace_id: str | None = None
    id: str | None = None

    def update(self, **_kwargs: Any) -> _NoopObservation:
        return self

    def end(self, **_kwargs: Any) -> None:
        return None


class _CompositeObservation:
    """Fan-out handle coordinating Langfuse, Arize AX, and LangSmith observations."""

    def __init__(self, lf_obs: Any | None, arize_obs: Any | None, ls_obs: Any | None) -> None:
        self._lf = lf_obs
        self._arize = arize_obs
        self._ls = ls_obs

    @property
    def trace_id(self) -> str | None:
        if self._lf is not None:
            val = getattr(self._lf, "trace_id", None)
            if val:
                return str(val)
        if self._ls is not None:
            val = getattr(self._ls, "trace_id", None)
            if val:
                return str(val)
        return None

    @property
    def id(self) -> str | None:
        if self._lf is not None:
            val = getattr(self._lf, "id", None)
            if val:
                return str(val)
        if self._ls is not None:
            val = getattr(self._ls, "run_id", None)
            if val:
                return str(val)
        return None

    def update(self, **kwargs: Any) -> _CompositeObservation:
        if self._lf is not None:
            try:
                self._lf.update(**kwargs)
            except Exception as exc:
                logger.debug("Langfuse observation update skipped: %s", exc)
        if self._arize is not None:
            self._arize.update(
                safe_input=kwargs.get("input"),
                safe_output=kwargs.get("output"),
                safe_metadata=kwargs.get("metadata"),
                model=kwargs.get("model"),
                usage_details=kwargs.get("usage_details"),
                level=kwargs.get("level"),
                status_message=kwargs.get("status_message"),
            )
        if self._ls is not None:
            self._ls.update(
                safe_input=kwargs.get("input"),
                safe_output=kwargs.get("output"),
                safe_metadata=kwargs.get("metadata"),
                model=kwargs.get("model"),
                usage_details=kwargs.get("usage_details"),
                level=kwargs.get("level"),
                status_message=kwargs.get("status_message"),
            )
        return self

    def end(self, **_kwargs: Any) -> None:
        return None


def redact_text(value: str, *, max_len: int = _MAX_STR_LEN) -> str:
    """Scrub secrets, emails, phone numbers, long numeric IDs, GPS, and data URIs."""
    cleaned = _DATA_URI_RE.sub("[redacted-media]", value)
    cleaned = _SECRET_RE.sub("[redacted-secret]", cleaned)
    cleaned = _EMAIL_RE.sub("[redacted-email]", cleaned)
    cleaned = _PHONE_RE.sub("[redacted-phone]", cleaned)
    cleaned = _LONG_ID_RE.sub("[redacted-id]", cleaned)
    cleaned = _GPS_RE.sub("[redacted-coords]", cleaned)
    cleaned = cleaned.strip()
    if len(cleaned) > max_len:
        return cleaned[: max_len - 3].rstrip() + "..."
    return cleaned


def redact_for_langfuse(value: Any, *, _depth: int = 0) -> Any:
    """Recursively redact sensitive keys/values and bound sizes for telemetry export."""
    if value is None or isinstance(value, (bool, int, float)):
        return value
    if isinstance(value, bytes):
        return f"[redacted-bytes:{len(value)}]"
    if isinstance(value, str):
        return redact_text(value)
    if _depth >= _MAX_DEPTH:
        return "[truncated-depth]"
    if isinstance(value, Mapping):
        out: dict[str, Any] = {}
        for idx, (raw_k, raw_v) in enumerate(value.items()):
            if idx >= _MAX_DICT_ITEMS:
                out["_truncated_keys"] = len(value) - _MAX_DICT_ITEMS
                break
            key = str(raw_k)
            if key.lower() in _FORBIDDEN_KEYS:
                out[key] = "[redacted-field]"
            else:
                out[key] = redact_for_langfuse(raw_v, _depth=_depth + 1)
        return out
    if isinstance(value, (list, tuple)):
        items = [redact_for_langfuse(v, _depth=_depth + 1) for v in value[:_MAX_LIST_ITEMS]]
        if len(value) > _MAX_LIST_ITEMS:
            items.append(f"[truncated:{len(value) - _MAX_LIST_ITEMS}]")
        return items
    return redact_text(str(value))


def mask_langfuse_data(*, data: Any, **_kwargs: Any) -> Any:
    """Langfuse SDK v5 `MaskFunction` hook enforcing redaction on all SDK fields."""
    return redact_for_langfuse(data)


def pseudonymize_user_id(raw_id: str | None) -> str | None:
    """Return a deterministic non-PII user identifier for Langfuse attribution."""
    if not raw_id:
        return None
    cleaned = raw_id.strip()
    if not cleaned:
        return None
    if cleaned in {"anonymous", "system"} or cleaned.startswith(("usr_", "test_")):
        return cleaned[:64]
    digest = hashlib.sha256(f"loksuno-langfuse:{cleaned}".encode()).hexdigest()[:12]
    return f"usr_{digest}"


def build_usage_details(
    *,
    prompt_tokens: int = 0,
    completion_tokens: int = 0,
    total_tokens: int = 0,
) -> dict[str, int] | None:
    """Build Langfuse `usage_details` dictionary omitting misleading all-zero entries."""
    p = max(0, int(prompt_tokens or 0))
    c = max(0, int(completion_tokens or 0))
    t = max(0, int(total_tokens or 0))
    if t == 0 and (p > 0 or c > 0):
        t = p + c
    if p == 0 and c == 0 and t == 0:
        return None
    details: dict[str, int] = {}
    if p > 0:
        details["input"] = p
    if c > 0:
        details["output"] = c
    if t > 0:
        details["total"] = t
    return details


def summarize_turn_messages(messages: list[Any], *, max_messages: int = 8) -> list[dict[str, Any]]:
    """Summarize chat/model messages safely (no system prompt body, no images, no thoughts)."""
    summarized: list[dict[str, Any]] = []
    # Keep last `max_messages` non-system turns for readable traces without leaking raw prompts.
    non_system = [m for m in messages if getattr(m, "role", None) != "system"]
    has_system = len(non_system) != len(messages)
    if has_system:
        summarized.append({"role": "system", "content": "[system-instructions-redacted]"})
    for msg in non_system[-max_messages:]:
        role = str(getattr(msg, "role", "unknown"))
        entry: dict[str, Any] = {
            "role": role,
            "content": redact_text(str(getattr(msg, "content", "") or ""), max_len=600),
        }
        tool_calls = getattr(msg, "tool_calls", None) or []
        if tool_calls:
            entry["tool_calls"] = [str(getattr(tc, "tool_name", "tool")) for tc in tool_calls[:10]]
        tool_name = getattr(msg, "tool_name", None)
        if tool_name:
            entry["tool_name"] = str(tool_name)
        images = getattr(msg, "images", None) or []
        if images:
            entry["image_count"] = len(images)
        summarized.append(entry)
    return summarized


def _resolve_config(settings: Settings | None = None) -> tuple[bool, str, str, str, str, str]:
    cfg = settings if settings is not None else get_settings()
    pk = (getattr(cfg, "langfuse_public_key", None) or "").strip()
    sk = (getattr(cfg, "langfuse_secret_key", None) or "").strip()
    base_url = (getattr(cfg, "langfuse_base_url", None) or "").strip() or (
        getattr(cfg, "langfuse_host", None) or ""
    ).strip()
    environment = (getattr(cfg, "langfuse_environment", None) or "").strip() or (
        getattr(cfg, "app_env", None) or "development"
    ).strip()
    release = (getattr(cfg, "app_version", None) or "0.1.0").strip()
    explicit_enabled = getattr(cfg, "langfuse_enabled", None)
    if explicit_enabled is False:
        return False, pk, sk, base_url, environment, release
    if explicit_enabled is None and (cfg.app_env or "").strip().lower() == "test":
        return False, pk, sk, base_url, environment, release
    enabled = bool(pk and sk and base_url)
    return enabled, pk, sk, base_url, environment, release


def get_langfuse_client(settings: Settings | None = None) -> Any | None:
    """Return lazily initialized singleton Langfuse client or None when disabled/unavailable."""
    global _cached_client, _client_signature
    enabled, pk, sk, base_url, environment, release = _resolve_config(settings)
    if not enabled:
        return None
    sig = (pk, sk, base_url, environment, release)
    with _client_lock:
        if _cached_client is not None and _client_signature == sig:
            return _cached_client
        try:
            from langfuse import Langfuse

            _cached_client = Langfuse(
                public_key=pk,
                secret_key=sk,
                base_url=base_url,
                environment=environment,
                release=release,
                mask=mask_langfuse_data,
            )
            _client_signature = sig
            logger.info(
                "Langfuse tracing initialized (base_url=%s, environment=%s).",
                base_url,
                environment,
            )
            return _cached_client
        except Exception as exc:
            logger.warning("Langfuse initialization failed; continuing without tracing: %s", exc)
            _cached_client = None
            _client_signature = None
            return None


def reset_langfuse_client_for_tests() -> None:
    """Reset cached client singleton (test isolation only)."""
    global _cached_client, _client_signature
    with _client_lock:
        _cached_client = None
        _client_signature = None


def is_in_active_generation() -> bool:
    """Return True if the current context is already inside a Langfuse `generation` span."""
    return _generation_active.get()


def langfuse_auth_check(settings: Settings | None = None) -> bool:
    """Verify Langfuse credentials and connectivity without raising on failures."""
    client = get_langfuse_client(settings)
    if client is None:
        return False
    try:
        return bool(client.auth_check())
    except Exception as exc:
        logger.warning("Langfuse auth_check failed: %s", exc)
        return False


def get_trace_url(trace_id: str, settings: Settings | None = None) -> str | None:
    """Return the Langfuse UI URL for a trace ID when the client is active."""
    client = get_langfuse_client(settings)
    if client is None or not trace_id:
        return None
    try:
        return client.get_trace_url(trace_id=trace_id)
    except Exception:
        return None


@contextmanager
def observe_operation(
    *,
    name: str,
    as_type: ObservationKind = "span",
    input: Any | None = None,
    output: Any | None = None,
    metadata: Mapping[str, Any] | None = None,
    model: str | None = None,
    model_parameters: dict[str, Any] | None = None,
    usage_details: dict[str, int] | None = None,
    settings: Settings | None = None,
) -> Iterator[Any]:
    """Fail-open context manager creating redacted spans across active backends.

    Fans out transparently to Langfuse, Arize AX (OpenInference), and LangSmith (RunTree)
    whenever each backend is configured and enabled.
    """
    from app.core.arize_tracing import start_arize_span
    from app.core.langsmith_tracing import start_langsmith_run

    safe_input = redact_for_langfuse(input) if input is not None else None
    safe_output = redact_for_langfuse(output) if output is not None else None
    safe_metadata = redact_for_langfuse(dict(metadata)) if metadata is not None else None
    safe_params = redact_for_langfuse(model_parameters) if model_parameters else None

    client = get_langfuse_client(settings)
    lf_ctx_mgr: Any | None = None
    lf_obs: Any | None = None
    lf_entered = False
    if client is not None:
        try:
            kwargs: dict[str, Any] = {"name": name, "as_type": as_type}
            if safe_input is not None:
                kwargs["input"] = safe_input
            if safe_output is not None:
                kwargs["output"] = safe_output
            if safe_metadata is not None:
                kwargs["metadata"] = safe_metadata
            if model:
                kwargs["model"] = model
            if safe_params:
                kwargs["model_parameters"] = safe_params
            if usage_details:
                kwargs["usage_details"] = usage_details
            lf_ctx_mgr = client.start_as_current_observation(**kwargs)
            lf_obs = lf_ctx_mgr.__enter__()
            lf_entered = True
        except Exception as exc:
            logger.debug("Langfuse observation start skipped (%s): %s", name, exc)
            lf_obs = None
            lf_ctx_mgr = None

    arize_obs = start_arize_span(
        name=name,
        as_type=as_type,
        safe_input=safe_input,
        safe_output=safe_output,
        safe_metadata=safe_metadata,
        model=model,
        model_parameters=safe_params,
        usage_details=usage_details,
        settings=settings,
    )
    ls_obs = start_langsmith_run(
        name=name,
        as_type=as_type,
        safe_input=safe_input,
        safe_output=safe_output,
        safe_metadata=safe_metadata,
        model=model,
        model_parameters=safe_params,
        usage_details=usage_details,
        settings=settings,
    )

    if lf_obs is None and arize_obs is None and ls_obs is None:
        yield _NoopObservation()
        return

    gen_token: Any | None = None
    if as_type == "generation":
        gen_token = _generation_active.set(True)

    obs = _CompositeObservation(lf_obs, arize_obs, ls_obs)
    try:
        yield obs
    except Exception as exc:
        err_msg = redact_text(f"{type(exc).__name__}: {exc}", max_len=300)
        if lf_obs is not None:
            try:
                lf_obs.update(level="ERROR", status_message=err_msg)
            except Exception:
                pass
        if arize_obs is not None:
            arize_obs.mark_error(exc, err_msg)
        if ls_obs is not None:
            ls_obs.mark_error(err_msg)
        raise
    finally:
        if gen_token is not None:
            _generation_active.reset(gen_token)
        if ls_obs is not None:
            ls_obs.finish()
        if arize_obs is not None:
            arize_obs.finish()
        if lf_entered and lf_ctx_mgr is not None:
            try:
                lf_ctx_mgr.__exit__(None, None, None)
            except Exception as exc:
                logger.debug("Langfuse observation exit skipped (%s): %s", name, exc)


@contextmanager
def propagate_trace_attributes(
    *,
    user_id: str | None = None,
    session_id: str | None = None,
    trace_name: str | None = None,
    tags: list[str] | None = None,
    metadata: Mapping[str, Any] | None = None,
    environment: str | None = None,
    settings: Settings | None = None,
) -> Iterator[None]:
    """Safely propagate trace-level attributes across Langfuse, Arize AX, and LangSmith."""
    from app.core.arize_tracing import pop_arize_attributes, push_arize_attributes
    from app.core.langsmith_tracing import pop_langsmith_attributes, push_langsmith_attributes

    safe_uid = pseudonymize_user_id(user_id)
    safe_sid = str(session_id).strip()[:200] if session_id else None
    safe_tags = (
        [redact_text(str(t), max_len=48) for t in tags[:10] if str(t).strip()] if tags else None
    )
    flat_meta: dict[str, str] = {}
    if metadata:
        for k, v in list(metadata.items())[:20]:
            if str(k).lower() in _FORBIDDEN_KEYS or v is None:
                continue
            flat_meta[str(k)[:64]] = redact_text(str(v), max_len=180)
    safe_env = str(environment).strip()[:64] if environment else None

    client = get_langfuse_client(settings)
    lf_ctx_mgr: Any | None = None
    lf_entered = False
    if client is not None:
        try:
            from langfuse import propagate_attributes

            kwargs: dict[str, Any] = {}
            if safe_uid:
                kwargs["user_id"] = safe_uid
            if safe_sid:
                kwargs["session_id"] = safe_sid
            if trace_name:
                kwargs["trace_name"] = str(trace_name).strip()[:120]
            if safe_tags:
                kwargs["tags"] = safe_tags
            if flat_meta:
                kwargs["metadata"] = flat_meta
            if safe_env:
                kwargs["environment"] = safe_env
            lf_ctx_mgr = propagate_attributes(**kwargs)
            lf_ctx_mgr.__enter__()
            lf_entered = True
        except Exception as exc:
            logger.debug("Langfuse propagate_attributes skipped: %s", exc)
            lf_ctx_mgr = None

    arize_tok = push_arize_attributes(
        user_id=safe_uid,
        session_id=safe_sid,
        tags=safe_tags,
        metadata=flat_meta or None,
        settings=settings,
    )
    ls_tok = push_langsmith_attributes(
        user_id=safe_uid,
        session_id=safe_sid,
        tags=safe_tags,
        metadata=flat_meta or None,
        settings=settings,
    )

    try:
        yield
    finally:
        pop_langsmith_attributes(ls_tok)
        pop_arize_attributes(arize_tok)
        if lf_entered and lf_ctx_mgr is not None:
            try:
                lf_ctx_mgr.__exit__(None, None, None)
            except Exception:
                pass


def safe_update_observation(
    obs: Any,
    *,
    input: Any | None = None,
    output: Any | None = None,
    metadata: Mapping[str, Any] | None = None,
    usage_details: dict[str, int] | None = None,
    level: Literal["DEBUG", "DEFAULT", "WARNING", "ERROR"] | None = None,
    status_message: str | None = None,
    model: str | None = None,
) -> None:
    """Update a Langfuse observation with redacted payloads, ignoring telemetry errors."""
    if obs is None or isinstance(obs, _NoopObservation):
        return
    try:
        kwargs: dict[str, Any] = {}
        if input is not None:
            kwargs["input"] = redact_for_langfuse(input)
        if output is not None:
            kwargs["output"] = redact_for_langfuse(output)
        if metadata is not None:
            kwargs["metadata"] = redact_for_langfuse(dict(metadata))
        if usage_details:
            kwargs["usage_details"] = usage_details
        if level is not None:
            kwargs["level"] = level
        if status_message is not None:
            kwargs["status_message"] = redact_text(status_message, max_len=300)
        if model:
            kwargs["model"] = model
        if kwargs:
            obs.update(**kwargs)
    except Exception as exc:
        logger.debug("Langfuse observation update skipped: %s", exc)


def flush_langfuse() -> None:
    """Flush buffered Langfuse, Arize AX, and LangSmith observations (safe no-op if inactive)."""
    with _client_lock:
        client = _cached_client
    if client is not None:
        try:
            client.flush()
        except Exception as exc:
            logger.warning("Langfuse flush failed: %s", exc)
    from app.core.arize_tracing import flush_arize
    from app.core.langsmith_tracing import flush_langsmith

    flush_arize()
    flush_langsmith()


def shutdown_langfuse() -> None:
    """Flush and cleanly shut down Langfuse, Arize AX, and LangSmith exporters."""
    global _cached_client, _client_signature
    with _client_lock:
        client = _cached_client
        _cached_client = None
        _client_signature = None
    if client is not None:
        try:
            client.shutdown()
        except Exception as exc:
            logger.warning("Langfuse shutdown failed: %s", exc)
    from app.core.arize_tracing import shutdown_arize
    from app.core.langsmith_tracing import shutdown_langsmith

    shutdown_arize()
    shutdown_langsmith()
