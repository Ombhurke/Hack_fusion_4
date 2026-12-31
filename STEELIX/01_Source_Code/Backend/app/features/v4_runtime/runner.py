"""Durable workflow step runner, pinned handler registry, and multi-worker pool."""

from __future__ import annotations

import concurrent.futures
import threading
from collections.abc import Callable
from dataclasses import dataclass, field
from typing import Any
from uuid import UUID

from .adapters import C1RuntimeAdapters
from .schemas import (
    ActionIntentRecord,
    AuthorityCheckContext,
    DurableJobRecord,
    StepOutcome,
    UncertainReceiptError,
    V4RuntimeError,
    WorkflowThreadState,
)
from .store import CapacityLimits, InMemoryV4RuntimeStore

PinnedStepHandler = Callable[["DurableExecutionContext"], StepOutcome]

_REGISTRY_LOCK = threading.RLock()
_PINNED_STEP_HANDLERS: dict[str, PinnedStepHandler] = {}


def register_v4_worker_handler(graph_revision: str, handler: PinnedStepHandler) -> None:
    """Register a pinned graph revision step handler for durable execution."""
    with _REGISTRY_LOCK:
        _PINNED_STEP_HANDLERS[graph_revision] = handler


def get_v4_worker_handler(graph_revision: str) -> PinnedStepHandler | None:
    """Resolve the pinned step handler for a graph revision."""
    with _REGISTRY_LOCK:
        return _PINNED_STEP_HANDLERS.get(graph_revision)


def clear_v4_worker_handlers() -> None:
    """Clear registered handlers (intended for isolated test cleanup)."""
    with _REGISTRY_LOCK:
        _PINNED_STEP_HANDLERS.clear()


@dataclass
class DurableExecutionContext:
    """Execution context handed to pinned durable workflow steps."""

    store: InMemoryV4RuntimeStore
    adapters: C1RuntimeAdapters
    job: DurableJobRecord
    thread: WorkflowThreadState
    worker_id: str
    lease_seconds: int
    authority_context: AuthorityCheckContext | None = None
    extra_handlers: dict[str, PinnedStepHandler] = field(default_factory=dict)

    def renew_lease(self, *, lease_seconds: int | None = None) -> DurableJobRecord:
        self.job = self.store.renew_lease(
            self.job.job_id,
            self.worker_id,
            expected_attempt=self.job.attempt_count,
            lease_seconds=lease_seconds or self.lease_seconds,
        )
        return self.job

    def check_authority(self) -> WorkflowThreadState:
        return self.store.verify_authority_and_lease(self.job, self.authority_context)

    def execute_idempotent_action(
        self,
        *,
        stable_action_key: str,
        action_kind: str,
        event_type: str,
        correlation_id: str,
        effect_fn: Callable[[], dict[str, Any]],
        external_checkpoint_fn: Callable[[str], None] | None = None,
        task_id: str | None = None,
        checkpoint_cursor: str | None = None,
    ) -> ActionIntentRecord:
        """Execute an external action with transactional intent + outbox + checkpoint reconcile."""
        self.check_authority()
        intent, should_dispatch = self.store.record_action_intent(
            case_id=self.job.case_id,
            stable_action_key=stable_action_key,
            action_kind=action_kind,
            epoch=self.job.workflow_epoch,
            worker_id=self.worker_id,
            job_id=self.job.job_id,
            expected_attempt=self.job.attempt_count,
            incident_id=self.job.incident_id,
            task_id=task_id,
            checkpoint_cursor=checkpoint_cursor or self.job.checkpoint_cursor,
        )
        if not should_dispatch:
            if intent.intent_status == "COMMITTED":
                return intent
            if intent.intent_status == "DISPATCHED_UNCERTAIN":
                raise UncertainReceiptError(
                    f"Action '{stable_action_key}' holds preserved uncertain receipt.",
                    receipt=intent.provider_receipt,
                    retryable=True,
                )

        try:
            receipt = effect_fn()
        except UncertainReceiptError as exc:
            self.store.mark_uncertain_receipt(
                stable_action_key=stable_action_key,
                receipt=exc.uncertain_receipt or {"status": "uncertain"},
                error_code=exc.error_code,
                error_detail=exc.detail,
                incident_id=self.job.incident_id,
                task_id=task_id,
            )
            raise

        cursor = checkpoint_cursor or self.job.checkpoint_cursor or f"cp:{stable_action_key}"
        if external_checkpoint_fn is not None:
            external_checkpoint_fn(stable_action_key)

        committed, _outbox = self.store.commit_action_intent_and_outbox(
            stable_action_key=stable_action_key,
            worker_id=self.worker_id,
            job_id=self.job.job_id,
            expected_attempt=self.job.attempt_count,
            event_type=event_type,
            correlation_id=correlation_id,
            safe_payload={"action_kind": action_kind, "receipt": receipt},
            provider_receipt=receipt,
            checkpoint_cursor=cursor,
            incident_id=self.job.incident_id,
            task_id=task_id,
        )
        return committed


class DurableWorkflowRunner:
    """Executes durable v4 jobs with authority checks, lease fencing, and retry bounds."""

    def __init__(
        self,
        store: InMemoryV4RuntimeStore,
        *,
        adapters: C1RuntimeAdapters | None = None,
        local_handlers: dict[str, PinnedStepHandler] | None = None,
        authority_resolver: Callable[[DurableJobRecord], AuthorityCheckContext | None]
        | None = None,
        lease_seconds: int = 120,
        base_backoff_seconds: float = 0.05,
    ) -> None:
        self._store = store
        self._adapters = adapters or C1RuntimeAdapters(store)
        self._local_handlers = dict(local_handlers or {})
        self._authority_resolver = authority_resolver
        self._lease_seconds = max(1, lease_seconds)
        self._base_backoff_seconds = max(0.01, base_backoff_seconds)

    def register_handler(self, graph_revision: str, handler: PinnedStepHandler) -> None:
        self._local_handlers[graph_revision] = handler

    def _resolve_handler(self, graph_revision: str) -> PinnedStepHandler | None:
        if graph_revision in self._local_handlers:
            return self._local_handlers[graph_revision]
        return get_v4_worker_handler(graph_revision)

    def process_claimed_job(self, job: DurableJobRecord, *, worker_id: str) -> str:
        """Execute a claimed job under active lease fencing and pinned graph revision."""
        try:
            authority_ctx = (
                self._authority_resolver(job)
                if self._authority_resolver is not None
                else AuthorityCheckContext(expected_epoch=job.workflow_epoch)
            )
            thread = self._store.verify_authority_and_lease(job, authority_ctx)

            if job.job_type == "v4_scheduled_wake" and (
                job.pinned_graph_revision not in self._local_handlers
                and get_v4_worker_handler(job.pinned_graph_revision) is None
            ):
                dispatch = self._adapters.dispatch_consultation_wake(job)
                self._store.complete_job(
                    job,
                    next_cursor=f"woken:{dispatch.cycle_id}",
                    checkpoint_payload={"last_wake_event_id": dispatch.event.event_id},
                )
                return "completed"

            handler = self._resolve_handler(job.pinned_graph_revision)
            if handler is None:
                raise V4RuntimeError(
                    "V4_PINNED_REVISION_NOT_FOUND",
                    f"No registered handler for pinned graph revision "
                    f"'{job.pinned_graph_revision}'.",
                    retryable=False,
                )

            ctx = DurableExecutionContext(
                store=self._store,
                adapters=self._adapters,
                job=job,
                thread=thread,
                worker_id=worker_id,
                lease_seconds=self._lease_seconds,
                authority_context=authority_ctx,
                extra_handlers=self._local_handlers,
            )
            outcome = handler(ctx)
            # Re-verify authority & lease before committing completion or wait
            self._store.verify_authority_and_lease(ctx.job, authority_ctx)

            if outcome.outcome_kind == "WAIT":
                self._store.persist_wait_and_release_lease(
                    ctx.job,
                    wait_kind=outcome.wait_kind or "EVENT_OR_TIMER",
                    resume_event_kind=outcome.resume_event_kind,
                    wake_at=outcome.wake_at,
                    cycle_id=outcome.cycle_id,
                    checkpoint_cursor=outcome.next_cursor,
                    checkpoint_payload=outcome.checkpoint_payload,
                )
                return "waiting"

            self._store.complete_job(
                ctx.job,
                next_cursor=outcome.next_cursor,
                checkpoint_payload=outcome.checkpoint_payload,
            )
            return "completed"
        except V4RuntimeError as exc:
            # Stale workers or revoked authority must fail safely without double-writing.
            live = self._store.get_job(job.job_id)
            if live is None or live.status != "LEASED" or live.lease_owner != worker_id:
                return "fenced"
            updated = self._store.fail_or_dead_letter_job(
                job,
                error_code=exc.error_code,
                error_detail=exc.detail,
                retryable=exc.retryable,
                base_backoff_seconds=self._base_backoff_seconds,
            )
            return "dead_letter" if updated.status == "DEAD_LETTER" else "failed"
        except Exception as exc:  # pragma: no cover - defensive runtime boundary
            live = self._store.get_job(job.job_id)
            if live is None or live.status != "LEASED" or live.lease_owner != worker_id:
                return "fenced"
            updated = self._store.fail_or_dead_letter_job(
                job,
                error_code=type(exc).__name__[:80],
                error_detail=str(exc) or "Unhandled v4 durable step failure",
                retryable=True,
                base_backoff_seconds=self._base_backoff_seconds,
            )
            return "dead_letter" if updated.status == "DEAD_LETTER" else "failed"

    def run_multi_worker_drain(
        self,
        *,
        worker_ids: tuple[str, ...] = ("v4-w1", "v4-w2", "v4-w3", "v4-w4"),
        limits: CapacityLimits | None = None,
        max_cycles: int = 200,
    ) -> dict[UUID, str]:
        """Run multiple concurrent worker identities draining ready queue items."""
        cfg = limits or CapacityLimits(
            max_concurrency=len(worker_ids),
            per_department_concurrency=max(2, len(worker_ids)),
            per_provider_concurrency=max(2, len(worker_ids)),
        )
        outcomes: dict[UUID, str] = {}
        with concurrent.futures.ThreadPoolExecutor(
            max_workers=len(worker_ids),
            thread_name_prefix="v4-durable-w",
        ) as pool:
            for _ in range(max_cycles):
                self._adapters.poll_due_timers()
                futures: dict[concurrent.futures.Future[str], UUID] = {}
                for w_id in worker_ids:
                    job = self._store.claim_next_job(
                        w_id,
                        lease_seconds=self._lease_seconds,
                        limits=cfg,
                    )
                    if job is not None:
                        fut = pool.submit(self.process_claimed_job, job, worker_id=w_id)
                        futures[fut] = job.job_id
                if not futures:
                    break
                for fut, job_id in futures.items():
                    outcomes[job_id] = fut.result()
        return outcomes
