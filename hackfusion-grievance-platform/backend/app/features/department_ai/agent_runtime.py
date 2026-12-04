"""LangGraph-backed Phase 2 Department AI Employee execution runtime.

Verified against `langgraph==1.2.25` and `langgraph-checkpoint==4.3.2`.
Implements a durable LangGraph `BaseCheckpointSaver`, tool-invocation idempotency,
pinned revisions, bounded budgets, and restart recovery ported from OpenMausBot / Ylar
(`server/runtime/runtime.ts`, `server/drivers/agents-mcp.ts`) under Apache License 2.0
(Copyright 2026 Milind Soni and OpenMausBot contributors).
"""

from __future__ import annotations

import base64
import json
import time
from collections.abc import Callable, Iterator, Sequence
from dataclasses import dataclass
from typing import Any, Literal, Protocol, TypedDict
from uuid import UUID

from langgraph.checkpoint.base import (
    WRITES_IDX_MAP,
    BaseCheckpointSaver,
    ChannelVersions,
    Checkpoint,
    CheckpointMetadata,
    CheckpointTuple,
    get_checkpoint_id,
    get_checkpoint_metadata,
)
from langgraph.graph import END, START, StateGraph

from app.features.ai_case.guardrails import redact_secrets
from app.features.department_ai.model_client import (
    DepartmentModelTransport,
    ModelRuntimeError,
    ModelToolCall,
    ModelTurnMessage,
    ToolSchemaSpec,
)
from app.features.department_ai.tools import (
    PHASE2_READ_TOOLS,
    Phase2ToolExecutor,
    PinnedToolExecutionContext,
    list_permitted_tool_schemas,
)


class ToolExecutionReceipt(TypedDict):
    call_id: str
    tool_name: str
    arguments_preview: dict[str, Any]
    allowed: bool
    policy_outcome: str
    summary: str
    output_preview: dict[str, Any]


class DepartmentAgentGraphState(TypedDict):
    thread_id: str
    run_id: str
    pinned_revision_id: str
    pinned_revision_number: int
    model_provider: str
    model_name: str
    temperature: float
    max_steps: int
    max_tool_calls: int
    max_tokens: int
    timeout_seconds: float
    elapsed_active_ms: int
    steps_used: int
    tool_calls_used: int
    messages: list[dict[str, Any]]
    pending_tool_calls: list[dict[str, Any]]
    tool_receipts: list[ToolExecutionReceipt]
    final_answer: str
    run_status: Literal["running", "waiting_for_input", "completed", "failed"]
    error_code: str | None
    error_detail: str | None


CheckpointSink = Callable[[str, dict[str, Any], dict[str, Any], int, int], None]


class DurableCheckpointStore(Protocol):
    """Durable persistence backend for LangGraph checkpoints and tool-invocation guards."""

    def save_checkpoint(
        self,
        run_id: UUID,
        checkpoint_ns: str,
        checkpoint_id: str,
        parent_checkpoint_id: str | None,
        checkpoint_type: str,
        checkpoint_b64: str,
        metadata_type: str,
        metadata_b64: str,
        blobs: list[dict[str, Any]],
    ) -> None: ...

    def save_checkpoint_writes(
        self,
        run_id: UUID,
        checkpoint_ns: str,
        checkpoint_id: str,
        task_id: str,
        task_path: str,
        writes: list[dict[str, Any]],
    ) -> None: ...

    def load_checkpoint_bundle(
        self,
        run_id: UUID,
        checkpoint_ns: str = "",
    ) -> dict[str, Any]: ...

    def get_tool_invocation(self, run_id: UUID, call_id: str) -> dict[str, Any] | None: ...

    def record_tool_invocation(
        self,
        run_id: UUID,
        call_id: str,
        tool_name: str,
        is_read_only: bool,
        status: str,
        receipt_json: dict[str, Any] | None = None,
        result_json: dict[str, Any] | None = None,
    ) -> None: ...


class _InProcessCheckpointStore:
    """Fallback store used only when no external durable store is supplied to the runner."""

    def __init__(self) -> None:
        self.checkpoints: dict[tuple[UUID, str], list[dict[str, Any]]] = {}
        self.blobs: dict[tuple[UUID, str, str, str], dict[str, Any]] = {}
        self.writes: dict[tuple[UUID, str, str, str, int], dict[str, Any]] = {}
        self.invocations: dict[tuple[UUID, str], dict[str, Any]] = {}

    def save_checkpoint(
        self,
        run_id: UUID,
        checkpoint_ns: str,
        checkpoint_id: str,
        parent_checkpoint_id: str | None,
        checkpoint_type: str,
        checkpoint_b64: str,
        metadata_type: str,
        metadata_b64: str,
        blobs: list[dict[str, Any]],
    ) -> None:
        for b in blobs:
            self.blobs[(run_id, checkpoint_ns, b["channel"], b["version"])] = {
                "checkpoint_ns": checkpoint_ns,
                **b,
            }
        items = self.checkpoints.setdefault((run_id, checkpoint_ns), [])
        items[:] = [c for c in items if c["checkpoint_id"] != checkpoint_id]
        items.append(
            {
                "checkpoint_ns": checkpoint_ns,
                "checkpoint_id": checkpoint_id,
                "parent_checkpoint_id": parent_checkpoint_id,
                "checkpoint_type": checkpoint_type,
                "checkpoint_b64": checkpoint_b64,
                "metadata_type": metadata_type,
                "metadata_b64": metadata_b64,
            }
        )
        items.sort(key=lambda c: c["checkpoint_id"], reverse=True)

    def save_checkpoint_writes(
        self,
        run_id: UUID,
        checkpoint_ns: str,
        checkpoint_id: str,
        task_id: str,
        task_path: str,
        writes: list[dict[str, Any]],
    ) -> None:
        for w in writes:
            key = (run_id, checkpoint_ns, checkpoint_id, task_id, int(w["idx"]))
            if key not in self.writes:
                self.writes[key] = {
                    "checkpoint_ns": checkpoint_ns,
                    "checkpoint_id": checkpoint_id,
                    "task_id": task_id,
                    "task_path": task_path,
                    **w,
                }

    def load_checkpoint_bundle(self, run_id: UUID, checkpoint_ns: str = "") -> dict[str, Any]:
        return {
            "checkpoints": list(self.checkpoints.get((run_id, checkpoint_ns), [])),
            "blobs": [
                v
                for (rid, ns, _, _), v in self.blobs.items()
                if rid == run_id and ns == checkpoint_ns
            ],
            "writes": sorted(
                [
                    v
                    for (rid, ns, _, _, _), v in self.writes.items()
                    if rid == run_id and ns == checkpoint_ns
                ],
                key=lambda x: (x["checkpoint_id"], x["task_id"], int(x["idx"])),
            ),
        }

    def get_tool_invocation(self, run_id: UUID, call_id: str) -> dict[str, Any] | None:
        return self.invocations.get((run_id, call_id))

    def record_tool_invocation(
        self,
        run_id: UUID,
        call_id: str,
        tool_name: str,
        is_read_only: bool,
        status: str,
        receipt_json: dict[str, Any] | None = None,
        result_json: dict[str, Any] | None = None,
    ) -> None:
        prev = self.invocations.get((run_id, call_id)) or {}
        self.invocations[(run_id, call_id)] = {
            "call_id": call_id,
            "tool_name": tool_name,
            "is_read_only": is_read_only,
            "status": status,
            "receipt_json": receipt_json if receipt_json is not None else prev.get("receipt_json"),
            "result_json": result_json if result_json is not None else prev.get("result_json"),
        }


class DurableDepartmentCheckpointSaver(BaseCheckpointSaver[str]):
    """LangGraph 1.2.25 BaseCheckpointSaver backed by a durable repository store."""

    def __init__(
        self,
        *,
        run_id: UUID,
        store: DurableCheckpointStore,
        on_checkpoint: CheckpointSink | None = None,
    ) -> None:
        super().__init__()
        self._run_id = run_id
        self._store = store
        self._on_checkpoint = on_checkpoint

    def _encode_typed(self, value: Any) -> tuple[str, str]:
        typ, raw = self.serde.dumps_typed(value)
        return typ, base64.b64encode(raw).decode("ascii")

    def _decode_typed(self, typ: str, b64: str) -> Any:
        raw = base64.b64decode(b64.encode("ascii")) if b64 else b""
        return self.serde.loads_typed((typ, raw))

    def put(
        self,
        config: Any,
        checkpoint: Checkpoint,
        metadata: CheckpointMetadata,
        new_versions: ChannelVersions,
    ) -> Any:
        c = checkpoint.copy()
        thread_id = config["configurable"]["thread_id"]
        checkpoint_ns = config["configurable"].get("checkpoint_ns", "")
        values: dict[str, Any] = c.pop("channel_values")  # type: ignore[misc]

        blobs: list[dict[str, Any]] = []
        for k, v in new_versions.items():
            if k in values:
                vt, vb64 = self._encode_typed(values[k])
            else:
                vt, vb64 = "empty", ""
            blobs.append(
                {
                    "channel": str(k),
                    "version": str(v),
                    "value_type": vt,
                    "value_b64": vb64,
                }
            )

        ckpt_type, ckpt_b64 = self._encode_typed(c)
        meta_type, meta_b64 = self._encode_typed(get_checkpoint_metadata(config, metadata))
        parent_id = config["configurable"].get("checkpoint_id")

        self._store.save_checkpoint(
            self._run_id,
            checkpoint_ns,
            checkpoint["id"],
            parent_id,
            ckpt_type,
            ckpt_b64,
            meta_type,
            meta_b64,
            blobs,
        )

        if self._on_checkpoint is not None and isinstance(values, dict) and values.get("run_id"):
            snapshot_payload = {
                "checkpoint_id": checkpoint["id"],
                "steps_used": int(values.get("steps_used", 0)),
                "tool_calls_used": int(values.get("tool_calls_used", 0)),
                "elapsed_active_ms": int(values.get("elapsed_active_ms", 0)),
                "run_status": values.get("run_status", "running"),
                "pinned_revision_id": values.get("pinned_revision_id"),
                "pinned_revision_number": values.get("pinned_revision_number"),
            }
            self._on_checkpoint(
                "department_ai.checkpoint_saved",
                {
                    "checkpoint_id": checkpoint["id"],
                    "steps_used": int(values.get("steps_used", 0)),
                    "tool_calls_used": int(values.get("tool_calls_used", 0)),
                    "elapsed_active_ms": int(values.get("elapsed_active_ms", 0)),
                    "run_status": values.get("run_status", "running"),
                },
                snapshot_payload,
                int(values.get("steps_used", 0)),
                int(values.get("tool_calls_used", 0)),
            )

        return {
            "configurable": {
                "thread_id": thread_id,
                "checkpoint_ns": checkpoint_ns,
                "checkpoint_id": checkpoint["id"],
            }
        }

    def put_writes(
        self,
        config: Any,
        writes: Sequence[tuple[str, Any]],
        task_id: str,
        task_path: str = "",
    ) -> None:
        checkpoint_ns = config["configurable"].get("checkpoint_ns", "")
        checkpoint_id = config["configurable"]["checkpoint_id"]
        encoded_writes: list[dict[str, Any]] = []
        for idx, (channel, value) in enumerate(writes):
            mapped_idx = WRITES_IDX_MAP.get(channel, idx)
            vt, vb64 = self._encode_typed(value)
            encoded_writes.append(
                {
                    "idx": mapped_idx,
                    "channel": str(channel),
                    "value_type": vt,
                    "value_b64": vb64,
                }
            )
        self._store.save_checkpoint_writes(
            self._run_id,
            checkpoint_ns,
            checkpoint_id,
            task_id,
            task_path,
            encoded_writes,
        )

    def _hydrate_tuple(
        self,
        thread_id: str,
        checkpoint_ns: str,
        row: dict[str, Any],
        blobs_map: dict[tuple[str, str], tuple[str, str]],
        writes_by_ckpt: dict[str, list[dict[str, Any]]],
    ) -> CheckpointTuple:
        checkpoint_id = row["checkpoint_id"]
        checkpoint_: Checkpoint = self._decode_typed(row["checkpoint_type"], row["checkpoint_b64"])
        channel_values: dict[str, Any] = {}
        for k, v in checkpoint_["channel_versions"].items():
            blob = blobs_map.get((str(k), str(v)))
            if blob and blob[0] != "empty":
                channel_values[str(k)] = self._decode_typed(blob[0], blob[1])

        pending_writes = [
            (
                w["task_id"],
                w["channel"],
                self._decode_typed(w["value_type"], w["value_b64"]),
            )
            for w in writes_by_ckpt.get(checkpoint_id, [])
        ]
        parent_id = row.get("parent_checkpoint_id")
        return CheckpointTuple(
            config={
                "configurable": {
                    "thread_id": thread_id,
                    "checkpoint_ns": checkpoint_ns,
                    "checkpoint_id": checkpoint_id,
                }
            },
            checkpoint={
                **checkpoint_,
                "channel_values": channel_values,
            },
            metadata=self._decode_typed(row["metadata_type"], row["metadata_b64"]),
            parent_config=(
                {
                    "configurable": {
                        "thread_id": thread_id,
                        "checkpoint_ns": checkpoint_ns,
                        "checkpoint_id": parent_id,
                    }
                }
                if parent_id
                else None
            ),
            pending_writes=pending_writes,
        )

    def get_tuple(self, config: Any) -> CheckpointTuple | None:
        thread_id = str(config["configurable"]["thread_id"])
        checkpoint_ns = str(config["configurable"].get("checkpoint_ns", ""))
        bundle = self._store.load_checkpoint_bundle(self._run_id, checkpoint_ns)
        ckpts: list[dict[str, Any]] = bundle.get("checkpoints") or []
        if not ckpts:
            return None

        blobs_map = {
            (str(b["channel"]), str(b["version"])): (str(b["value_type"]), str(b["value_b64"]))
            for b in bundle.get("blobs") or []
        }
        writes_by_ckpt: dict[str, list[dict[str, Any]]] = {}
        for w in bundle.get("writes") or []:
            writes_by_ckpt.setdefault(str(w["checkpoint_id"]), []).append(w)

        requested_id = get_checkpoint_id(config)
        target: dict[str, Any] | None = None
        if requested_id:
            target = next((c for c in ckpts if c["checkpoint_id"] == requested_id), None)
        else:
            target = max(ckpts, key=lambda c: str(c["checkpoint_id"]))
        if target is None:
            return None
        return self._hydrate_tuple(thread_id, checkpoint_ns, target, blobs_map, writes_by_ckpt)

    def list(
        self,
        config: Any | None,
        *,
        filter: dict[str, Any] | None = None,
        before: Any | None = None,
        limit: int | None = None,
    ) -> Iterator[CheckpointTuple]:
        if config is None:
            return
        thread_id = str(config["configurable"]["thread_id"])
        checkpoint_ns = str(config["configurable"].get("checkpoint_ns", ""))
        requested_id = get_checkpoint_id(config)
        before_id = get_checkpoint_id(before) if before else None

        bundle = self._store.load_checkpoint_bundle(self._run_id, checkpoint_ns)
        blobs_map = {
            (str(b["channel"]), str(b["version"])): (str(b["value_type"]), str(b["value_b64"]))
            for b in bundle.get("blobs") or []
        }
        writes_by_ckpt: dict[str, list[dict[str, Any]]] = {}
        for w in bundle.get("writes") or []:
            writes_by_ckpt.setdefault(str(w["checkpoint_id"]), []).append(w)

        ckpts = sorted(
            bundle.get("checkpoints") or [],
            key=lambda c: str(c["checkpoint_id"]),
            reverse=True,
        )
        emitted = 0
        for row in ckpts:
            cid = str(row["checkpoint_id"])
            if requested_id and cid != requested_id:
                continue
            if before_id and cid >= before_id:
                continue
            tup = self._hydrate_tuple(thread_id, checkpoint_ns, row, blobs_map, writes_by_ckpt)
            if filter and not all(tup.metadata.get(k) == v for k, v in filter.items()):
                continue
            yield tup
            emitted += 1
            if limit is not None and emitted >= limit:
                return


@dataclass(frozen=True)
class RunExecutionResult:
    status: Literal["completed", "waiting_for_input", "failed"]
    assistant_text: str | None
    steps_used: int
    tool_calls_used: int
    duration_ms: int
    elapsed_active_ms: int
    error_code: str | None
    error_detail: str | None
    tool_receipts: list[ToolExecutionReceipt]
    checkpoint_state: dict[str, Any]


def _serialize_message(msg: ModelTurnMessage) -> dict[str, Any]:
    return {
        "role": msg.role,
        "content": msg.content,
        "tool_calls": [
            {
                "call_id": tc.call_id,
                "tool_name": tc.tool_name,
                "arguments": dict(tc.arguments),
                "thought_signature": tc.thought_signature,
                "has_provider_call_id": tc.has_provider_call_id,
            }
            for tc in msg.tool_calls
        ],
        "tool_call_id": msg.tool_call_id,
        "tool_name": msg.tool_name,
    }


def _deserialize_messages(raw_list: list[dict[str, Any]]) -> list[ModelTurnMessage]:
    return [
        ModelTurnMessage(
            role=item["role"],
            content=str(item.get("content", "")),
            tool_calls=[
                ModelToolCall(
                    call_id=tc["call_id"],
                    tool_name=tc["tool_name"],
                    arguments=dict(tc.get("arguments") or {}),
                    thought_signature=tc.get("thought_signature"),
                    has_provider_call_id=bool(tc.get("has_provider_call_id", False)),
                )
                for tc in item.get("tool_calls") or []
            ],
            tool_call_id=item.get("tool_call_id"),
            tool_name=item.get("tool_name"),
        )
        for item in raw_list
    ]


def build_pinned_system_prompt(
    config_snapshot: dict[str, Any],
    *,
    permitted_tools: list[ToolSchemaSpec],
    attached_grievance_ref: str | None = None,
) -> str:
    emp_name = config_snapshot.get("employee_name", "Department AI Employee")
    dept_name = config_snapshot.get("department_name", "Department")
    dept_code = config_snapshot.get("source_department_id", "")
    purpose = config_snapshot.get("purpose", "")
    instructions = str(config_snapshot.get("instructions", "")).strip()
    scope_mode = config_snapshot.get("scope_mode", "department_all")
    jurs = config_snapshot.get("resolved_jurisdictions") or []
    jur_names = ", ".join(f"{j.get('name')} ({j.get('jurisdiction_code')})" for j in jurs)

    tool_lines = (
        "\n".join(f"- {t.name}: {t.description}" for t in permitted_tools)
        if permitted_tools
        else (
            "- None (answer only from general procedural guidance without claiming live case facts)"
        )
    )

    sections = [
        (
            f"You are {emp_name}, the authorized AI coordinator for {dept_name} ({dept_code}).\n"
            f"Purpose: {purpose}"
        ),
        (
            f"Scope Policy:\n"
            f"- Scope mode: {scope_mode}"
            + (f"\n- Authorized jurisdictions: {jur_names}" if jur_names else "")
            + "\n- Phase 2 supports read-only case inspection. Never claim to modify official "
            "case status, assignments, or external emails.\n"
            "- Only cite grievance facts actually returned by an authorized tool call in this "
            "conversation. Never fabricate case status, deadlines, or unseen records.\n"
            "- If a grievance lookup fails or is denied for scope/permission reasons, state "
            "that limitation clearly."
        ),
        f"Permitted Tools:\n{tool_lines}",
    ]
    if attached_grievance_ref:
        sections.append(
            "Context Attachment:\nThe officer attached grievance reference "
            f"'{attached_grievance_ref}'. "
            "Use an authorized case tool if you need its live details."
        )
    if instructions:
        sections.append(f"Published Department Instructions:\n{instructions}")
    return "\n\n".join(sections)


class DepartmentEmployeeGraphRunner:
    """Executes or resumes one officer turn using LangGraph StateGraph + durable checkpoints."""

    def __init__(
        self,
        transport: DepartmentModelTransport,
        tool_executor: Phase2ToolExecutor,
    ) -> None:
        self._transport = transport
        self._tool_executor = tool_executor

    def _compile_and_execute(
        self,
        *,
        thread_id: UUID,
        run_id: UUID,
        published_revision_id: UUID,
        published_revision_number: int,
        config_snapshot: dict[str, Any],
        tool_context: PinnedToolExecutionContext,
        checkpoint_store: DurableCheckpointStore | None,
        initial_state: DepartmentAgentGraphState | None,
        base_elapsed_ms: int = 0,
        authorize_scope: Callable[[], PinnedToolExecutionContext] | None = None,
        on_event: CheckpointSink | None = None,
    ) -> RunExecutionResult:
        segment_started_mono = time.monotonic()
        active_store = checkpoint_store or _InProcessCheckpointStore()
        permitted_tools = list_permitted_tool_schemas(tool_context)

        def _current_elapsed_ms() -> int:
            return base_elapsed_ms + max(0, int((time.monotonic() - segment_started_mono) * 1000))

        def _emit(
            event_type: str,
            payload: dict[str, Any],
            checkpoint_payload: dict[str, Any] | None = None,
            steps: int | None = None,
            tools: int | None = None,
        ) -> None:
            if on_event is not None:
                on_event(
                    event_type,
                    payload,
                    checkpoint_payload or {},
                    steps or 0,
                    tools or 0,
                )

        def call_model_node(state: DepartmentAgentGraphState) -> dict[str, Any]:
            if authorize_scope is not None:
                authorize_scope()
            elapsed_ms = _current_elapsed_ms()
            remaining_budget = state["timeout_seconds"] - (elapsed_ms / 1000.0)
            if remaining_budget <= 0.2:
                return {
                    "elapsed_active_ms": elapsed_ms,
                    "run_status": "failed",
                    "error_code": "BUDGET_EXHAUSTED",
                    "error_detail": (
                        f"Run duration budget ({state['timeout_seconds']:.0f}s) exhausted."
                    ),
                    "pending_tool_calls": [],
                }
            if state["steps_used"] >= state["max_steps"]:
                return {
                    "elapsed_active_ms": elapsed_ms,
                    "run_status": "failed",
                    "error_code": "BUDGET_EXHAUSTED",
                    "error_detail": (
                        f"Maximum steps per run ({state['max_steps']}) reached before completion."
                    ),
                    "pending_tool_calls": [],
                }

            next_step = state["steps_used"] + 1
            msgs = _deserialize_messages(state["messages"])
            try:
                resp = self._transport.complete_turn(
                    provider=state["model_provider"],
                    model=state["model_name"],
                    temperature=state["temperature"],
                    messages=msgs,
                    tools=permitted_tools,
                    timeout_seconds=remaining_budget,
                    max_tokens=state["max_tokens"],
                )
            except ModelRuntimeError as exc:
                elapsed_after = _current_elapsed_ms()
                _emit(
                    "department_ai.model_failed",
                    {"step": next_step, "error_code": exc.code},
                    steps=next_step,
                    tools=state["tool_calls_used"],
                )
                return {
                    "steps_used": next_step,
                    "elapsed_active_ms": elapsed_after,
                    "run_status": "failed",
                    "error_code": exc.code,
                    "error_detail": exc.detail,
                    "pending_tool_calls": [],
                }

            elapsed_after = _current_elapsed_ms()
            assistant_msg = ModelTurnMessage(
                role="assistant",
                content=resp.text or "",
                tool_calls=list(resp.tool_calls),
            )
            updated_messages = [*state["messages"], _serialize_message(assistant_msg)]

            if resp.tool_calls:
                _emit(
                    "department_ai.model_requested_tools",
                    {
                        "step": next_step,
                        "tool_names": [tc.tool_name for tc in resp.tool_calls],
                    },
                    steps=next_step,
                    tools=state["tool_calls_used"],
                )
                return {
                    "steps_used": next_step,
                    "elapsed_active_ms": elapsed_after,
                    "messages": updated_messages,
                    "pending_tool_calls": [
                        {
                            "call_id": tc.call_id,
                            "tool_name": tc.tool_name,
                            "arguments": dict(tc.arguments),
                            "thought_signature": tc.thought_signature,
                            "has_provider_call_id": tc.has_provider_call_id,
                        }
                        for tc in resp.tool_calls
                    ],
                }

            final_text = redact_secrets((resp.text or "").strip())
            if not final_text:
                return {
                    "steps_used": next_step,
                    "elapsed_active_ms": elapsed_after,
                    "run_status": "failed",
                    "error_code": "MALFORMED_MODEL_RESPONSE",
                    "error_detail": "Model finished without generating text or tool calls.",
                    "pending_tool_calls": [],
                }
            return {
                "steps_used": next_step,
                "elapsed_active_ms": elapsed_after,
                "messages": updated_messages,
                "pending_tool_calls": [],
                "final_answer": final_text,
                "run_status": "waiting_for_input" if resp.needs_user_input else "completed",
            }

        def execute_tools_node(state: DepartmentAgentGraphState) -> dict[str, Any]:
            pending = state["pending_tool_calls"]
            used = state["tool_calls_used"]
            new_messages = list(state["messages"])
            receipts = list(state["tool_receipts"])
            seen_call_ids = {r["call_id"] for r in receipts}

            for tc in pending:
                t_name = str(tc["tool_name"])
                c_id = str(tc["call_id"])
                args = dict(tc.get("arguments") or {})

                existing_inv = active_store.get_tool_invocation(run_id, c_id)
                if existing_inv and existing_inv.get("status") in {"succeeded", "denied"}:
                    cached_receipt = existing_inv.get("receipt_json")
                    cached_result = existing_inv.get("result_json") or {}
                    if cached_receipt and c_id not in seen_call_ids:
                        receipts.append(cached_receipt)
                        seen_call_ids.add(c_id)
                        used += 1
                    new_messages.append(
                        _serialize_message(
                            ModelTurnMessage(
                                role="tool",
                                content=json.dumps(cached_result, ensure_ascii=False, default=str),
                                tool_call_id=c_id,
                                tool_name=t_name,
                            )
                        )
                    )
                    continue

                if used >= state["max_tool_calls"]:
                    return {
                        "elapsed_active_ms": _current_elapsed_ms(),
                        "tool_calls_used": used,
                        "messages": new_messages,
                        "tool_receipts": receipts,
                        "run_status": "failed",
                        "error_code": "BUDGET_EXHAUSTED",
                        "error_detail": (f"Tool call budget ({state['max_tool_calls']}) exceeded."),
                        "pending_tool_calls": [],
                    }

                is_read_only = t_name in PHASE2_READ_TOOLS
                if (
                    existing_inv
                    and existing_inv.get("status") == "started"
                    and not existing_inv.get("is_read_only", True)
                ):
                    active_store.record_tool_invocation(
                        run_id,
                        c_id,
                        t_name,
                        False,
                        "uncertain",
                    )
                    return {
                        "elapsed_active_ms": _current_elapsed_ms(),
                        "tool_calls_used": used,
                        "messages": new_messages,
                        "tool_receipts": receipts,
                        "run_status": "failed",
                        "error_code": "UNCERTAIN_WRITE_INTERRUPTED",
                        "error_detail": (
                            f"Non-idempotent tool '{t_name}' was interrupted mid-execution."
                        ),
                        "pending_tool_calls": [],
                    }

                current_ctx = authorize_scope() if authorize_scope is not None else tool_context
                active_store.record_tool_invocation(run_id, c_id, t_name, is_read_only, "started")
                outcome = self._tool_executor.execute_gated_call(current_ctx, t_name, args)
                used += 1

                sanitized_args = {k: redact_secrets(str(v))[:160] for k, v in args.items()}
                receipt: ToolExecutionReceipt = {
                    "call_id": c_id,
                    "tool_name": t_name,
                    "arguments_preview": sanitized_args,
                    "allowed": outcome.allowed,
                    "policy_outcome": outcome.policy_outcome,
                    "summary": outcome.safe_summary,
                    "output_preview": outcome.result_payload,
                }
                active_store.record_tool_invocation(
                    run_id,
                    c_id,
                    t_name,
                    is_read_only,
                    "succeeded" if outcome.allowed else "denied",
                    receipt_json=dict(receipt),
                    result_json=dict(outcome.result_payload),
                )
                receipts.append(receipt)
                seen_call_ids.add(c_id)
                _emit(
                    "department_ai.tool_executed"
                    if outcome.allowed
                    else "department_ai.tool_denied",
                    {
                        "tool_name": t_name,
                        "policy_outcome": outcome.policy_outcome,
                        "summary": outcome.safe_summary,
                        "grievance_id": str(outcome.grievance_id) if outcome.grievance_id else None,
                    },
                    steps=state["steps_used"],
                    tools=used,
                )
                tool_msg = ModelTurnMessage(
                    role="tool",
                    content=json.dumps(outcome.result_payload, ensure_ascii=False, default=str),
                    tool_call_id=c_id,
                    tool_name=t_name,
                )
                new_messages.append(_serialize_message(tool_msg))

            return {
                "elapsed_active_ms": _current_elapsed_ms(),
                "tool_calls_used": used,
                "messages": new_messages,
                "pending_tool_calls": [],
                "tool_receipts": receipts,
            }

        def route_after_model(state: DepartmentAgentGraphState) -> str:
            if state["run_status"] != "running":
                return "end"
            if state["pending_tool_calls"]:
                return "tools"
            return "end"

        builder: StateGraph[DepartmentAgentGraphState] = StateGraph(DepartmentAgentGraphState)
        builder.add_node("call_model", call_model_node)
        builder.add_node("execute_tools", execute_tools_node)
        builder.add_edge(START, "call_model")
        builder.add_conditional_edges(
            "call_model",
            route_after_model,
            {"tools": "execute_tools", "end": END},
        )
        builder.add_edge("execute_tools", "call_model")

        saver = DurableDepartmentCheckpointSaver(
            run_id=run_id,
            store=active_store,
            on_checkpoint=on_event,
        )
        graph = builder.compile(checkpointer=saver)
        max_steps = max(
            1,
            min(
                int((config_snapshot.get("operational_limits") or {}).get("max_steps_per_run", 8)),
                25,
            ),
        )
        cfg = {
            "configurable": {"thread_id": f"{thread_id}:{run_id}"},
            "recursion_limit": max(8, (max_steps + 2) * 2),
        }

        if initial_state is None:
            saved_tuple = saver.get_tuple(cfg)
            if saved_tuple is None:
                raise RuntimeError("No durable LangGraph checkpoint found to resume run.")
            saved_elapsed = int(
                (saved_tuple.checkpoint["channel_values"] or {}).get("elapsed_active_ms", 0)
            )
            base_elapsed_ms = max(base_elapsed_ms, saved_elapsed)

        final_state = graph.invoke(initial_state, config=cfg)
        elapsed_total_ms = max(_current_elapsed_ms(), int(final_state.get("elapsed_active_ms", 0)))
        segment_duration_ms = max(1, int((time.monotonic() - segment_started_mono) * 1000))
        final_status = final_state["run_status"]
        if final_status == "running":
            final_status = "failed"
            error_code = final_state.get("error_code") or "EXECUTION_INCOMPLETE"
            error_detail = (
                final_state.get("error_detail") or "Agent graph ended without a final answer."
            )
        else:
            error_code = final_state.get("error_code")
            error_detail = final_state.get("error_detail")

        checkpoint_snapshot = {
            "thread_id": str(thread_id),
            "run_id": str(run_id),
            "pinned_revision_id": str(published_revision_id),
            "pinned_revision_number": published_revision_number,
            "steps_used": int(final_state["steps_used"]),
            "tool_calls_used": int(final_state["tool_calls_used"]),
            "elapsed_active_ms": elapsed_total_ms,
            "status": final_status,
            "error_code": error_code,
        }
        return RunExecutionResult(
            status=final_status,  # type: ignore[arg-type]
            assistant_text=final_state["final_answer"] or None,
            steps_used=int(final_state["steps_used"]),
            tool_calls_used=int(final_state["tool_calls_used"]),
            duration_ms=max(segment_duration_ms, elapsed_total_ms),
            elapsed_active_ms=elapsed_total_ms,
            error_code=error_code,
            error_detail=error_detail,
            tool_receipts=list(final_state["tool_receipts"]),
            checkpoint_state=checkpoint_snapshot,
        )

    def run_turn(
        self,
        *,
        thread_id: UUID,
        run_id: UUID,
        published_revision_id: UUID,
        published_revision_number: int,
        config_snapshot: dict[str, Any],
        tool_context: PinnedToolExecutionContext,
        prior_messages: list[ModelTurnMessage],
        user_message: str,
        attached_grievance_ref: str | None = None,
        checkpoint_store: DurableCheckpointStore | None = None,
        authorize_scope: Callable[[], PinnedToolExecutionContext] | None = None,
        on_event: CheckpointSink | None = None,
    ) -> RunExecutionResult:
        limits = config_snapshot.get("operational_limits") or {}
        max_steps = max(1, min(int(limits.get("max_steps_per_run", 8)), 25))
        max_tool_calls = max(1, min(int(limits.get("max_tool_calls_per_run", 12)), 50))
        max_tokens = max(256, min(int(limits.get("max_tokens_per_run", 4096)), 64000))
        timeout_seconds = max(2.0, min(float(limits.get("timeout_seconds", 45)), 300.0))

        permitted_tools = list_permitted_tool_schemas(tool_context)
        system_prompt = build_pinned_system_prompt(
            config_snapshot,
            permitted_tools=permitted_tools,
            attached_grievance_ref=attached_grievance_ref,
        )
        initial_messages: list[dict[str, Any]] = [
            _serialize_message(ModelTurnMessage(role="system", content=system_prompt)),
            *[_serialize_message(m) for m in prior_messages[-12:]],
            _serialize_message(ModelTurnMessage(role="user", content=user_message)),
        ]
        init_state: DepartmentAgentGraphState = {
            "thread_id": str(thread_id),
            "run_id": str(run_id),
            "pinned_revision_id": str(published_revision_id),
            "pinned_revision_number": published_revision_number,
            "model_provider": str(config_snapshot.get("model_provider", "google_gemini")),
            "model_name": str(config_snapshot.get("model_name", "gemini-2.5-flash")),
            "temperature": float(config_snapshot.get("temperature", 0.2)),
            "max_steps": max_steps,
            "max_tool_calls": max_tool_calls,
            "max_tokens": max_tokens,
            "timeout_seconds": timeout_seconds,
            "elapsed_active_ms": 0,
            "steps_used": 0,
            "tool_calls_used": 0,
            "messages": initial_messages,
            "pending_tool_calls": [],
            "tool_receipts": [],
            "final_answer": "",
            "run_status": "running",
            "error_code": None,
            "error_detail": None,
        }
        return self._compile_and_execute(
            thread_id=thread_id,
            run_id=run_id,
            published_revision_id=published_revision_id,
            published_revision_number=published_revision_number,
            config_snapshot=config_snapshot,
            tool_context=tool_context,
            checkpoint_store=checkpoint_store,
            initial_state=init_state,
            base_elapsed_ms=0,
            authorize_scope=authorize_scope,
            on_event=on_event,
        )

    def resume_run(
        self,
        *,
        thread_id: UUID,
        run_id: UUID,
        published_revision_id: UUID,
        published_revision_number: int,
        config_snapshot: dict[str, Any],
        tool_context: PinnedToolExecutionContext,
        checkpoint_store: DurableCheckpointStore,
        elapsed_active_ms: int = 0,
        authorize_scope: Callable[[], PinnedToolExecutionContext] | None = None,
        on_event: CheckpointSink | None = None,
    ) -> RunExecutionResult:
        """Resume an interrupted run strictly from its persisted LangGraph checkpoint."""
        return self._compile_and_execute(
            thread_id=thread_id,
            run_id=run_id,
            published_revision_id=published_revision_id,
            published_revision_number=published_revision_number,
            config_snapshot=config_snapshot,
            tool_context=tool_context,
            checkpoint_store=checkpoint_store,
            initial_state=None,
            base_elapsed_ms=elapsed_active_ms,
            authorize_scope=authorize_scope,
            on_event=on_event,
        )
