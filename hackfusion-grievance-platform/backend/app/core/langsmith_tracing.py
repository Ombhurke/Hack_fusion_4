"""Fail-open, PII-redacted LangSmith tracing via official `langsmith.RunTree`.

Design invariants:
- Never sends unredacted PII, API keys, bearer tokens, GPS coords, base64 images,
  or chain-of-thought (`AGENTS.md`).
- Supports regional LangSmith endpoints (`LANGSMITH_ENDPOINT`, e.g., AWS US
  `https://aws.api.smith.langchain.com`).
- Maps `agent` -> `chain`, `generation` -> `llm`, `tool` -> `tool`, attaching
  `ls_provider`, `ls_model_name`, and `usage_metadata` for token & cost tracking.
- Auto-disabled when `app_env == "test"` unless `LANGSMITH_TRACING=true`.
"""

from __future__ import annotations

import logging
import threading
from collections.abc import Mapping
from contextvars import ContextVar
from typing import Any

from app.core.config import Settings, get_settings

logger = logging.getLogger("loksuno.observability.langsmith")

_client_lock = threading.Lock()
_cached_client: Any | None = None
_client_signature: tuple[str, str, str] | None = None

_run_stack: ContextVar[tuple[Any, ...]] = ContextVar("loksuno_langsmith_run_stack", default=())
_active_attrs: ContextVar[dict[str, Any] | None] = ContextVar(
    "loksuno_langsmith_active_attrs", default=None
)

_RUN_TYPE_MAP = {
    "agent": "chain",
    "generation": "llm",
    "tool": "tool",
    "embedding": "embedding",
    "chain": "chain",
    "retriever": "retriever",
    "evaluator": "chain",
    "guardrail": "chain",
    "span": "chain",
}


def _resolve_langsmith_config(settings: Settings | None = None) -> tuple[bool, str, str, str]:
    cfg = settings if settings is not None else get_settings()
    api_key = (getattr(cfg, "langsmith_api_key", None) or "").strip()
    endpoint = (
        getattr(cfg, "langsmith_endpoint", None) or "https://api.smith.langchain.com"
    ).strip() or "https://api.smith.langchain.com"
    project = (
        getattr(cfg, "langsmith_project", None) or "loksuno-grievance-platform"
    ).strip() or "loksuno-grievance-platform"
    explicit = getattr(cfg, "langsmith_tracing", None)
    if explicit is False:
        return False, api_key, endpoint, project
    if explicit is None and (cfg.app_env or "").strip().lower() == "test":
        return False, api_key, endpoint, project
    return bool(api_key), api_key, endpoint, project


def get_langsmith_client(settings: Settings | None = None) -> Any | None:
    """Return lazily initialized singleton LangSmith Client or None when disabled."""
    global _cached_client, _client_signature
    enabled, api_key, endpoint, project = _resolve_langsmith_config(settings)
    if not enabled:
        return None
    sig = (api_key, endpoint, project)
    with _client_lock:
        if _cached_client is not None and _client_signature == sig:
            return _cached_client
        try:
            from langsmith import Client

            _cached_client = Client(api_key=api_key, api_url=endpoint)
            _client_signature = sig
            logger.info(
                "LangSmith tracing initialized (endpoint=%s, project=%s).", endpoint, project
            )
            return _cached_client
        except Exception as exc:
            logger.warning("LangSmith initialization failed; continuing without it: %s", exc)
            _cached_client = None
            _client_signature = None
            return None


def reset_langsmith_for_tests() -> None:
    global _cached_client, _client_signature
    with _client_lock:
        _cached_client = None
        _client_signature = None


def _to_inputs_dict(value: Any | None) -> dict[str, Any]:
    if value is None:
        return {}
    if isinstance(value, Mapping):
        return dict(value)
    return {"input": value}


def _to_outputs_dict(value: Any | None) -> dict[str, Any] | None:
    if value is None:
        return None
    if isinstance(value, Mapping):
        return dict(value)
    return {"output": value}


def _to_usage_metadata(usage_details: dict[str, int] | None) -> dict[str, int] | None:
    if not usage_details:
        return None
    p = int(usage_details.get("input", 0) or 0)
    c = int(usage_details.get("output", 0) or 0)
    t = int(usage_details.get("total", 0) or (p + c))
    if p == 0 and c == 0 and t == 0:
        return None
    return {"input_tokens": p, "output_tokens": c, "total_tokens": t}


class LangSmithRunHandle:
    """Handle encapsulating a nested LangSmith `RunTree`."""

    def __init__(self, run_tree: Any, stack_token: Any) -> None:
        self._run = run_tree
        self._stack_token = stack_token
        self._outputs: dict[str, Any] | None = None
        self._error: str | None = None

    @property
    def trace_id(self) -> str | None:
        val = getattr(self._run, "trace_id", None)
        return str(val) if val else None

    @property
    def run_id(self) -> str | None:
        val = getattr(self._run, "id", None)
        return str(val) if val else None

    def update(
        self,
        *,
        safe_input: Any | None = None,
        safe_output: Any | None = None,
        safe_metadata: Mapping[str, Any] | None = None,
        model: str | None = None,
        usage_details: dict[str, int] | None = None,
        level: str | None = None,
        status_message: str | None = None,
    ) -> None:
        try:
            set_kwargs: dict[str, Any] = {}
            if safe_input is not None:
                set_kwargs["inputs"] = _to_inputs_dict(safe_input)
            if safe_output is not None:
                out_dict = _to_outputs_dict(safe_output)
                self._outputs = out_dict
                set_kwargs["outputs"] = out_dict
            meta: dict[str, Any] = {}
            if isinstance(safe_metadata, Mapping):
                meta.update(safe_metadata)
            if model:
                meta["ls_model_name"] = str(model)
            if meta:
                set_kwargs["metadata"] = meta
            usage_meta = _to_usage_metadata(usage_details)
            if usage_meta is not None:
                set_kwargs["usage_metadata"] = usage_meta
            if set_kwargs:
                self._run.set(**set_kwargs)
            if level == "ERROR" and status_message:
                self._error = status_message[:300]
        except Exception as exc:
            logger.debug("LangSmith run update skipped: %s", exc)

    def mark_error(self, message: str) -> None:
        self._error = message[:300]

    def finish(self) -> None:
        try:
            self._run.end(outputs=self._outputs, error=self._error)
            self._run.post(exclude_child_runs=True)
        except Exception as exc:
            logger.debug("LangSmith run finish skipped: %s", exc)
        finally:
            _run_stack.reset(self._stack_token)


def start_langsmith_run(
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
) -> LangSmithRunHandle | None:
    """Start a nested LangSmith `RunTree` using the singleton client."""
    enabled, _, _, project = _resolve_langsmith_config(settings)
    if not enabled:
        return None
    client = get_langsmith_client(settings)
    if client is None:
        return None
    try:
        from langsmith import RunTree

        attrs = _active_attrs.get() or {}
        meta: dict[str, Any] = dict(attrs.get("metadata") or {})
        if isinstance(safe_metadata, Mapping):
            meta.update(safe_metadata)
        if model:
            meta["ls_model_name"] = str(model)
        provider = None
        if isinstance(model_parameters, Mapping) and model_parameters.get("provider"):
            provider = str(model_parameters["provider"])
        elif isinstance(safe_metadata, Mapping) and safe_metadata.get("provider"):
            provider = str(safe_metadata["provider"])
        if provider:
            meta["ls_provider"] = (
                "google_genai" if provider in {"google_gemini", "gemini"} else provider
            )
        if attrs.get("session_id"):
            meta["session_id"] = str(attrs["session_id"])
        if attrs.get("user_id"):
            meta["user_id"] = str(attrs["user_id"])

        stack = _run_stack.get()
        if stack:
            child_kwargs: dict[str, Any] = {
                "name": name,
                "run_type": _RUN_TYPE_MAP.get(as_type, "chain"),
                "inputs": _to_inputs_dict(safe_input),
                "extra": {"metadata": meta},
            }
            if attrs.get("tags"):
                child_kwargs["tags"] = list(attrs["tags"])
            rt = stack[-1].create_child(**child_kwargs)
        else:
            rt_kwargs: dict[str, Any] = {
                "name": name,
                "run_type": _RUN_TYPE_MAP.get(as_type, "chain"),
                "inputs": _to_inputs_dict(safe_input),
                "project_name": project,
                "client": client,
                "metadata": meta,
            }
            if attrs.get("tags"):
                rt_kwargs["tags"] = list(attrs["tags"])
            rt = RunTree(**rt_kwargs)

        usage_meta = _to_usage_metadata(usage_details)
        if usage_meta is not None:
            rt.set(usage_metadata=usage_meta)
        out_dict = _to_outputs_dict(safe_output)
        handle = LangSmithRunHandle(rt, _run_stack.set((*stack, rt)))
        if out_dict is not None:
            handle.update(safe_output=out_dict)
        return handle
    except Exception as exc:
        logger.debug("LangSmith run start skipped (%s): %s", name, exc)
        return None


def push_langsmith_attributes(
    *,
    user_id: str | None = None,
    session_id: str | None = None,
    tags: list[str] | None = None,
    metadata: Mapping[str, Any] | None = None,
    settings: Settings | None = None,
) -> Any | None:
    if get_langsmith_client(settings) is None:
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

    stack = _run_stack.get()
    if stack:
        try:
            extra_meta = dict(cur.get("metadata") or {})
            if cur.get("session_id"):
                extra_meta["session_id"] = str(cur["session_id"])
            if cur.get("user_id"):
                extra_meta["user_id"] = str(cur["user_id"])
            set_kwargs: dict[str, Any] = {}
            if extra_meta:
                set_kwargs["metadata"] = extra_meta
            if cur.get("tags"):
                set_kwargs["tags"] = list(cur["tags"])
            if set_kwargs:
                stack[-1].set(**set_kwargs)
        except Exception:
            pass
    return token


def pop_langsmith_attributes(token: Any | None) -> None:
    if token is not None:
        _active_attrs.reset(token)


def flush_langsmith() -> None:
    with _client_lock:
        client = _cached_client
    if client is None:
        return
    try:
        client.flush()
    except Exception as exc:
        logger.warning("LangSmith flush failed: %s", exc)


def shutdown_langsmith() -> None:
    global _cached_client, _client_signature
    with _client_lock:
        client = _cached_client
        _cached_client = None
        _client_signature = None
    if client is None:
        return
    try:
        client.flush()
    except Exception as exc:
        logger.warning("LangSmith shutdown flush failed: %s", exc)
