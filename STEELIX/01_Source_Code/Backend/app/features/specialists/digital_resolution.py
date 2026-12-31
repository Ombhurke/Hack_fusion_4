"""Narrow verified routine digital resolution gate (zero in-memory store in production).

Protects all HackFusion safety invariants:
- `C028_AUTO_RESOLUTION_ENABLED` stays **False** until the full DB reassignment chain
  is proven end-to-end against an isolated local PostgreSQL instance.
- Sensitive & identity-hiding categories can NEVER auto-resolve.
- Physical repair work can NEVER auto-resolve (routing correction != physical repair).
- AI can NEVER automatically reject a grievance or determine legal liability.
- Production mode (`app_env != "test"`) strictly REJECTS `InMemoryDigitalRecordStore`.
- Exact `case_id`, `epoch`, `version`, and canonical `category_master` destination binding
  — never mutates an arbitrary model-supplied department or leaves stale owners attached.
"""

from __future__ import annotations

from dataclasses import dataclass

from app.features.v4_decisions import (
    CanonicalDecisionEngine,
    DecisionCommitRequest,
    DecisionEvaluationInput,
    DigitalCorrectionPayload,
    DigitalCorrectionPort,
    InMemoryDigitalRecordStore,
)

# Feature gate: keep False until live local PostgreSQL reassignment chain is proven.
C028_AUTO_RESOLUTION_ENABLED: bool = False


@dataclass(frozen=True)
class DigitalResolutionCheckResult:
    allowed: bool
    outcome: str
    controlling_rule_id: str
    blocker_codes: tuple[str, ...]
    readback_verified: bool
    receipt_ref: str | None
    rationale: str


def evaluate_and_verify_digital_resolution(
    *,
    app_env: str,
    case_id: str,
    epoch: int,
    department_id: str,
    owner_id: str,
    sensitive: bool,
    identity_hiding: bool,
    is_physical_work: bool,
    auto_resolution_allowed: bool,
    confidence: float,
    confidence_threshold: float = 0.85,
    target_record_id: str | None,
    field_name: str | None,
    new_value: str | None,
    digital_port: DigitalCorrectionPort | None,
    decision_engine: CanonicalDecisionEngine | None = None,
    allow_c028_auto_resolution: bool = C028_AUTO_RESOLUTION_ENABLED,
) -> DigitalResolutionCheckResult:
    """Strictly verify routine digital auto-resolution eligibility and read-back."""
    if sensitive or identity_hiding:
        return DigitalResolutionCheckResult(
            allowed=False,
            outcome="HELD_FOR_HUMAN_REVIEW",
            controlling_rule_id="R01",
            blocker_codes=("SENSITIVE_OR_IDENTITY_HIDING_NEVER_AUTO_CLOSE",),
            readback_verified=False,
            receipt_ref=None,
            rationale="Sensitive or identity-hiding cases must never auto-resolve.",
        )
    if is_physical_work:
        return DigitalResolutionCheckResult(
            allowed=False,
            outcome="HELD_FOR_PROOF",
            controlling_rule_id="R03",
            blocker_codes=("PHYSICAL_WORK_REQUIRES_PROOF_AND_HUMAN_REVIEW",),
            readback_verified=False,
            receipt_ref=None,
            rationale="Physical repairs require verified field proof and human review.",
        )
    if not auto_resolution_allowed or not allow_c028_auto_resolution:
        return DigitalResolutionCheckResult(
            allowed=False,
            outcome="HELD_FOR_HUMAN_REVIEW",
            controlling_rule_id="R01",
            blocker_codes=(
                "C028_AUTO_RESOLUTION_DISABLED_PENDING_DB_PROOF"
                if auto_resolution_allowed
                else "CATEGORY_AUTO_RESOLUTION_DISABLED",
            ),
            readback_verified=False,
            receipt_ref=None,
            rationale="Automatic digital resolution disabled until live DB chain is verified.",
        )
    if confidence < confidence_threshold:
        return DigitalResolutionCheckResult(
            allowed=False,
            outcome="HELD_FOR_HUMAN_REVIEW",
            controlling_rule_id="R02",
            blocker_codes=("CONFIDENCE_BELOW_AUTO_THRESHOLD",),
            readback_verified=False,
            receipt_ref=None,
            rationale=f"Confidence {confidence:.2f} is below threshold {confidence_threshold:.2f}.",
        )
    if digital_port is None:
        return DigitalResolutionCheckResult(
            allowed=False,
            outcome="HELD_FOR_HUMAN_REVIEW",
            controlling_rule_id="R08",
            blocker_codes=("DIGITAL_CORRECTION_PORT_UNAVAILABLE",),
            readback_verified=False,
            receipt_ref=None,
            rationale="No authoritative DigitalCorrectionPort supplied.",
        )
    if isinstance(digital_port, InMemoryDigitalRecordStore) and app_env.strip().lower() != "test":
        raise RuntimeError(
            "InMemoryDigitalRecordStore is strictly forbidden outside app_env='test'."
        )
    if not target_record_id or not field_name or new_value is None:
        return DigitalResolutionCheckResult(
            allowed=False,
            outcome="HELD_FOR_HUMAN_REVIEW",
            controlling_rule_id="R08",
            blocker_codes=("MISSING_DIGITAL_CORRECTION_TARGET",),
            readback_verified=False,
            receipt_ref=None,
            rationale="Routine digital correction target/field/value incomplete.",
        )

    engine = decision_engine or CanonicalDecisionEngine(digital_store=digital_port)
    eval_input = DecisionEvaluationInput(
        case_id=case_id,
        packet_id=f"pkt-{case_id}-e{epoch}",
        expected_epoch=epoch,
        current_epoch=epoch,
        department_id=department_id,
        expected_department_id=department_id,
        is_sensitive=False,
        identity_hiding=False,
        is_physical_work=False,
        auto_resolution_allowed=True,
        model_confidence=confidence,
        confidence_threshold=confidence_threshold,
        owner_id=owner_id,
    )
    preview = engine.preview(eval_input)
    if not preview.can_auto_resolve_digital:
        return DigitalResolutionCheckResult(
            allowed=False,
            outcome="HELD_FOR_HUMAN_REVIEW",
            controlling_rule_id=preview.controlling_rule_id,
            blocker_codes=tuple(b.blocker_code for b in preview.blockers),
            readback_verified=False,
            receipt_ref=None,
            rationale="CanonicalDecisionEngine blocked digital auto-resolution.",
        )

    commit_res = engine.commit(
        DecisionCommitRequest(
            idempotency_key=f"dec-dig-{case_id}-e{epoch}",
            actor_id="AI_SYSTEM",
            actor_kind="AI_SYSTEM",
            rationale="Routine digital correction verified via independent read-back.",
            digital_correction=DigitalCorrectionPayload(
                target_record_id=target_record_id,
                field_name=field_name,
                new_value=new_value,
            ),
        ),
        eval_input,
    )
    if not commit_res.digital_readback_verified:
        return DigitalResolutionCheckResult(
            allowed=False,
            outcome="HELD_FOR_HUMAN_REVIEW",
            controlling_rule_id="R08",
            blocker_codes=("DIGITAL_READBACK_MISMATCH",),
            readback_verified=False,
            receipt_ref=None,
            rationale="Independent digital read-back failed to verify the change.",
        )
    return DigitalResolutionCheckResult(
        allowed=True,
        outcome="ROUTING_CORRECTED_PENDING_PERSISTED_TRANSITION",
        controlling_rule_id="R08",
        blocker_codes=(),
        readback_verified=True,
        receipt_ref=(
            commit_res.digital_effect_receipt.receipt_ref
            if commit_res.digital_effect_receipt
            else None
        ),
        rationale=(
            "Digital correction verified by read-back; case is NOT marked RESOLVED until "
            "canonical persisted transition commits."
        ),
    )


class PostgresC028RoutingCorrectionPort:
    """Hardened DB-backed `DigitalCorrectionPort` exclusively for `C028` routing errors.

    UNVERIFIED against live local PostgreSQL until local Supabase (`:54321` / `:54322`) is up.
    Strict invariants:
    - Exact `case_id == target_record_id`, `expected_epoch`, and `expected_version` binding.
    - Only permits `field_name == 'department_id'` on `C028` (`sensitive=false`,
      `identity_hiding=false`, `auto_resolution_allowed=true`).
    - Requires `routing_error_confirmed=True` and `conflicting_evidence=False`.
    - Derives destination from authoritative `app.category_master` mapping for the underlying
      issue category (`authorized_target_category_id`), NEVER an arbitrary model-supplied department.
    - Rejects no-op reroutes (`new_dept == current_dept`).
    - Atomically updates `department_id`, clears stale `assigned_officer_id`, bumps `version`,
      and appends `app.grievance_status_history` (never mutates `department_id` silently alone).
    """

    def __init__(
        self,
        conn: object,
        *,
        expected_case_id: str,
        expected_epoch: int,
        expected_version: int,
        authorized_target_category_id: str,
        routing_error_confirmed: bool = False,
        conflicting_evidence: bool = False,
    ) -> None:
        self._conn = conn
        self._expected_case_id = str(expected_case_id)
        self._expected_epoch = int(expected_epoch)
        self._expected_version = int(expected_version)
        self._authorized_target_category_id = authorized_target_category_id.strip().upper()
        self._routing_error_confirmed = bool(routing_error_confirmed)
        self._conflicting_evidence = bool(conflicting_evidence)

    def apply_correction(
        self,
        *,
        case_id: str,
        target_record_id: str,
        field_name: str,
        new_value: str,
    ) -> dict[str, object]:
        if field_name != "department_id":
            raise PermissionError(
                f"PostgresC028RoutingCorrectionPort forbids mutating field '{field_name}'."
            )
        if case_id != self._expected_case_id or target_record_id != self._expected_case_id:
            raise PermissionError("Target grievance ID does not match exact bound case_id.")
        if not self._routing_error_confirmed:
            raise PermissionError("Explicit routing_error_confirmed=True required for C028 reroute.")
        if self._conflicting_evidence:
            raise PermissionError("Conflicting evidence present; hold C028 case for officer review.")

        conn: object = self._conn
        # Verify epoch on canonical workflow thread.
        t_row = conn.execute(  # type: ignore[attr-defined]
            """
            SELECT epoch
            FROM app.v4_workflow_threads
            WHERE grievance_id = %s::uuid
            ORDER BY updated_at DESC
            LIMIT 1
            """,
            (target_record_id,),
        ).fetchone()
        if t_row is None or int(t_row[0]) != self._expected_epoch:
            raise RuntimeError(
                f"Stale workflow epoch: expected {self._expected_epoch}, found {t_row[0] if t_row else None}."
            )

        g_row = conn.execute(  # type: ignore[attr-defined]
            """
            SELECT g.id::text, g.category_id, g.department_id::text, d.source_department_id,
                   g.version, g.status, cm.sensitive, cm.identity_hiding, cm.auto_resolution_allowed
            FROM app.grievances g
            JOIN app.category_master cm ON cm.category_id = g.category_id
            JOIN app.departments d ON d.id = g.department_id
            WHERE g.id = %s::uuid
            LIMIT 1
            """,
            (target_record_id,),
        ).fetchone()
        if g_row is None:
            raise ValueError(f"Grievance '{target_record_id}' not found.")
        if str(g_row[1]).upper() != "C028":
            raise PermissionError(
                f"Automated routing correction only permitted for C028 (got '{g_row[1]}')."
            )
        if bool(g_row[6]) or bool(g_row[7]) or not bool(g_row[8]):
            raise PermissionError("Policy forbids automatic correction on sensitive/disallowed row.")
        if str(g_row[5]).upper() in {"RESOLVED", "CLOSED", "REJECTED", "WITHDRAWN"}:
            raise PermissionError(f"Cannot reroute terminal grievance status '{g_row[5]}'.")
        if int(g_row[4]) != self._expected_version:
            raise RuntimeError(
                f"Stale grievance version: expected {self._expected_version}, found {g_row[4]}."
            )

        # Derive authoritative destination strictly from app.category_master (never model input).
        dest_row = conn.execute(  # type: ignore[attr-defined]
            """
            SELECT d.id::text, d.source_department_id, cm.sensitive, cm.identity_hiding
            FROM app.category_master cm
            JOIN app.departments d ON d.id = cm.responsible_department_id
            WHERE cm.category_id = %s
            LIMIT 1
            """,
            (self._authorized_target_category_id,),
        ).fetchone()
        if dest_row is None:
            raise ValueError(
                f"Authorized target category '{self._authorized_target_category_id}' not found."
            )
        if bool(dest_row[2]) or bool(dest_row[3]):
            raise PermissionError("Target category is sensitive/identity-hiding; hold for officer.")

        derived_dept_uuid, derived_dept_code = str(dest_row[0]), str(dest_row[1]).upper()
        if new_value.strip().upper() != derived_dept_code:
            raise PermissionError(
                f"Requested department '{new_value}' does not match category_master destination "
                f"'{derived_dept_code}' for '{self._authorized_target_category_id}'."
            )

        current_dept_code = str(g_row[3]).upper()
        if derived_dept_code == current_dept_code:
            raise ValueError(f"No-op C028 reroute rejected: already assigned to {current_dept_code}.")

        # Canonical routing update: change department, clear stale assignee, bump version.
        updated = conn.execute(  # type: ignore[attr-defined]
            """
            UPDATE app.grievances
            SET department_id = %s::uuid,
                assigned_officer_id = NULL,
                version = version + 1,
                updated_at = now()
            WHERE id = %s::uuid
              AND version = %s
            RETURNING version
            """,
            (derived_dept_uuid, target_record_id, self._expected_version),
        ).fetchone()
        if updated is None:
            raise RuntimeError("Optimistic concurrency update failed during C028 reroute.")

        conn.execute(  # type: ignore[attr-defined]
            """
            INSERT INTO app.grievance_status_history (
                grievance_id, from_status, to_status, actor_kind, reason_code, safe_note
            )
            VALUES (%s::uuid, %s, %s, 'system', 'C028_ROUTING_CORRECTION', %s)
            """,
            (
                target_record_id,
                str(g_row[5]),
                str(g_row[5]),
                f"Routing corrected {current_dept_code}->{derived_dept_code} via {self._authorized_target_category_id} (assignee cleared).",
            ),
        )
        return {
            "case_id": case_id,
            "target_record_id": target_record_id,
            "field_name": field_name,
            "before_value": current_dept_code,
            "after_value": derived_dept_code,
            "new_version": int(updated[0]),
            "receipt_ref": f"c028-reroute:{target_record_id}:e{self._expected_epoch}:v{updated[0]}",
        }

    def read_back(self, *, target_record_id: str, field_name: str) -> str | None:
        if field_name != "department_id" or target_record_id != self._expected_case_id:
            return None
        row = self._conn.execute(  # type: ignore[attr-defined]
            """
            SELECT d.source_department_id
            FROM app.grievances g
            JOIN app.departments d ON d.id = g.department_id
            WHERE g.id = %s::uuid
            LIMIT 1
            """,
            (target_record_id,),
        ).fetchone()
        return str(row[0]).upper() if row and row[0] else None
