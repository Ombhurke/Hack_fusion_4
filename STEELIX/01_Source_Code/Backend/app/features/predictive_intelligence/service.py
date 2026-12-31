"""Read-only Predictive Intelligence service with strict source separation and fail-closed ML.

Design guarantees:
- Existing deterministic SLA calculator/risk (`features/sla/risk.py`) remains authoritative.
- Experimental ML model artifact (`sla_breach_demo_v2`) is SHA-256 verified before loading.
  If missing, corrupted, or disabled, inference fails closed to deterministic SLA fallback.
- `SYNTHETIC_DEMO` data (mock_grievance_history.csv) and `LIVE_OPERATIONAL` DB records are
  NEVER blended into one unlabeled metric.
- Sensitive / identity-hiding records are excluded from broad hotspot buckets and always force
  `human_review_required=True` and `auto_close_allowed=False`.
- No raw complaint text, personal identifiers, or model chain-of-thought is emitted in outputs.
"""

from __future__ import annotations

import csv
import hashlib
import json
import logging
import math
import uuid
from collections import Counter, defaultdict
from datetime import UTC, date, datetime, timedelta
from pathlib import Path
from typing import Any

from app.core.config import Settings, get_settings
from app.core.database import open_rls_transaction
from app.features.predictive_intelligence.schemas import (
    CaseRiskResponse,
    DepartmentDemandResponse,
    HotspotItem,
    HotspotsResponse,
    ModelHealthItem,
    ModelsHealthResponse,
    PolicyGateSummary,
    PredictionRecord,
    PreventiveRecommendationItem,
    PreventiveRecommendationsResponse,
    RiskBand,
    SourceKind,
    WeeklyVolumePoint,
)
from app.features.sla.risk import (
    load_category_historical_durations,
    predict_sla_deadline_risk,
)

logger = logging.getLogger("loksuno.predictive_intelligence")

from app.core.paths import resolve_repo_root

_REPO_ROOT = resolve_repo_root()
DEFAULT_ARTIFACT_DIR = _REPO_ROOT / "data" / "processed" / "ml_artifacts" / "sla_breach_demo_v2"
DEFAULT_ARTIFACTS_ROOT = _REPO_ROOT / "data" / "processed" / "ml_artifacts"
DEFAULT_HISTORY_CSV = _REPO_ROOT / "data" / "source" / "mock_grievance_history.csv"

MIN_DEMAND_WEEKS = 12
MIN_DEMAND_RECORDS = 100
DEFAULT_MIN_CELL_THRESHOLD = 5
SCOPED_OFFICER_MIN_CELL_THRESHOLD = 3


def _sha256_file(path: Path) -> str:
    return hashlib.sha256(path.read_bytes()).hexdigest()


def _season_for_month(month: int) -> str:
    if month in {6, 7, 8, 9}:
        return "monsoon"
    if month in {10, 11, 12, 1, 2}:
        return "post_monsoon_winter"
    return "summer"


def _now_iso() -> str:
    return datetime.now(UTC).isoformat()


def _to_bool(val: Any) -> bool:
    return str(val or "").strip().lower() in {"true", "1", "yes"}


def _parse_iso_date(raw: str | None) -> date | None:
    s = (raw or "").strip()
    if not s:
        return None
    try:
        return date.fromisoformat(s[:10])
    except ValueError:
        return None


def _iso_week_start(dt: date) -> str:
    monday = dt - timedelta(days=dt.weekday())
    return monday.isoformat()


class LoadedMlArtifact:
    """Verified in-memory handle to the optional experimental SLA-breach classifier."""

    def __init__(
        self,
        *,
        manifest: dict[str, Any],
        bundle: dict[str, Any],
        checksum_verified: bool,
    ) -> None:
        self.manifest = manifest
        self.bundle = bundle
        self.checksum_verified = checksum_verified

    @property
    def model_version(self) -> str:
        return str(self.manifest.get("model_version") or "unknown")

    @property
    def label_version(self) -> str:
        return str(self.manifest.get("label_version") or "calendar_days_approx_v1")

    @property
    def is_calibrated(self) -> bool:
        return bool(self.manifest.get("is_calibrated", False))

    @property
    def high_risk_threshold(self) -> float:
        return float((self.manifest.get("thresholds") or {}).get("high_risk", 0.50))

    @property
    def medium_risk_threshold(self) -> float:
        return float((self.manifest.get("thresholds") or {}).get("medium_risk", 0.35))

    def predict_probability(
        self,
        *,
        category_id: str,
        subcategory: str,
        department_code: str,
        taluka: str,
        locality: str,
        priority: str,
        sla_days: float,
        submitted_at: datetime,
        complaint_text: str = "",
    ) -> tuple[float, RiskBand, list[str]]:
        import numpy as np

        cat_cols: list[str] = list(self.bundle["categorical_features"])
        num_cols: list[str] = list(self.bundle["numeric_features"])
        text_col: str = str(self.bundle["text_feature"])
        cols = cat_cols + num_cols + [text_col]

        values: dict[str, Any] = {
            "category_id": category_id.strip(),
            "subcategory": subcategory.strip(),
            "department_id": department_code.strip().upper(),
            "broad_location_taluka": taluka.strip(),
            "broad_location_locality": locality.strip(),
            "priority": priority.strip().upper(),
            "submission_weekday": str(submitted_at.weekday()),
            "submission_month": str(submitted_at.month),
            "submission_season": _season_for_month(submitted_at.month),
            "sla_days": float(sla_days),
            "complaint_text": complaint_text.strip() if self.bundle.get("include_text") else "",
        }
        x_mat = np.array([[values[c] for c in cols]], dtype=object)
        raw_prob = float(self.bundle["pipeline"].predict_proba(x_mat)[0, 1])

        calibrator = self.bundle.get("calibrator")
        if calibrator is not None and self.is_calibrated:
            eps = 1e-6
            clipped = min(1.0 - eps, max(eps, raw_prob))
            logit = np.array([[math.log(clipped / (1.0 - clipped))]], dtype=float)
            prob = float(calibrator.predict_proba(logit)[0, 1])
        else:
            prob = raw_prob

        prob = round(min(1.0, max(0.0, prob)), 4)
        if prob >= self.high_risk_threshold:
            band: RiskBand = "HIGH"
        elif prob >= self.medium_risk_threshold:
            band = "MEDIUM"
        else:
            band = "LOW"

        reasons = [
            f"category={category_id.strip() or 'unknown'}",
            f"department={department_code.strip().upper() or 'unknown'}",
            f"sla_days={sla_days:.1f}",
            f"priority={priority.strip().upper() or 'unknown'}",
            f"season={values['submission_season']}",
        ]
        if taluka.strip():
            reasons.append(f"taluka={taluka.strip()}")
        return prob, band, reasons


class PredictiveIntelligenceService:
    """Read-only prediction, hotspot, demand, recommendation, and model-health service."""

    def __init__(
        self,
        settings: Settings | None = None,
        *,
        artifact_dir: Path | None = None,
        history_csv: Path | None = None,
    ) -> None:
        self._settings = settings or get_settings()
        self._artifact_dir = artifact_dir or DEFAULT_ARTIFACT_DIR
        self._history_csv = history_csv or DEFAULT_HISTORY_CSV
        self._artifact: LoadedMlArtifact | None = None
        self._artifact_error: str | None = None
        self._artifact_checked = False

    def _load_artifact_if_valid(self) -> LoadedMlArtifact | None:
        if self._artifact_checked:
            return self._artifact
        self._artifact_checked = True

        manifest_path = self._artifact_dir / "manifest.json"
        if not manifest_path.exists():
            self._artifact_error = "MODEL_MANIFEST_MISSING"
            return None

        try:
            manifest = json.loads(manifest_path.read_text(encoding="utf-8"))
        except (OSError, json.JSONDecodeError) as exc:
            self._artifact_error = f"MODEL_MANIFEST_INVALID:{type(exc).__name__}"
            logger.warning("Predictive model manifest invalid: %s", exc)
            return None

        if not manifest.get("enabled_in_demo", False):
            self._artifact_error = "MODEL_DISABLED"
            return None

        artifact_file = str(manifest.get("artifact_file") or "model.joblib")
        expected_sha = str(manifest.get("artifact_sha256") or "").strip().lower()
        model_path = (self._artifact_dir / artifact_file).resolve()

        # Prevent path traversal outside artifact_dir
        try:
            model_path.relative_to(self._artifact_dir.resolve())
        except ValueError:
            self._artifact_error = "MODEL_PATH_INVALID"
            return None

        if not model_path.exists() or not expected_sha:
            self._artifact_error = "MODEL_ARTIFACT_MISSING"
            return None

        actual_sha = _sha256_file(model_path).lower()
        if actual_sha != expected_sha:
            self._artifact_error = "MODEL_CHECKSUM_MISMATCH"
            logger.error("Refusing to load ML artifact due to SHA-256 mismatch.")
            return None

        try:
            import joblib

            bundle = joblib.load(model_path)
            if not isinstance(bundle, dict) or "pipeline" not in bundle:
                self._artifact_error = "MODEL_BUNDLE_INVALID"
                return None
        except Exception as exc:  # noqa: BLE001 — fail closed to deterministic fallback
            self._artifact_error = f"MODEL_LOAD_FAILED:{type(exc).__name__}"
            logger.warning("ML artifact unavailable; using deterministic fallback: %s", exc)
            return None

        self._artifact = LoadedMlArtifact(
            manifest=manifest,
            bundle=bundle,
            checksum_verified=True,
        )
        self._artifact_error = None
        return self._artifact

    @staticmethod
    def _build_policy_gate(
        *,
        is_sensitive: bool,
        identity_hiding: bool,
        auto_resolution_allowed: bool,
        extra_reasons: list[str] | None = None,
    ) -> PolicyGateSummary:
        reasons: list[str] = list(extra_reasons or [])
        if is_sensitive:
            reasons.append("SENSITIVE_CATEGORY_MANDATORY_HUMAN_REVIEW")
        if identity_hiding:
            reasons.append("IDENTITY_HIDING_PROTECTED_CASE")
        if not auto_resolution_allowed:
            reasons.append("AUTO_RESOLUTION_DISABLED_BY_CATEGORY_MASTER")
        if not reasons:
            reasons.append("ADVISORY_PREDICTION_REQUIRES_OFFICER_REVIEW")
        return PolicyGateSummary(
            is_sensitive=is_sensitive,
            identity_hiding=identity_hiding,
            auto_resolution_allowed=auto_resolution_allowed,
            human_review_required=True,
            auto_close_allowed=False,
            policy_gate_reasons=reasons,
        )

    def get_case_risk(
        self,
        *,
        actor_user_id: uuid.UUID,
        grievance_ref_or_id: str,
        pinned_department_id: uuid.UUID | None = None,
        allowed_jurisdiction_ids: tuple[uuid.UUID, ...] = (),
        scope_mode: str = "department_all",
        include_reasons: bool = True,
    ) -> CaseRiskResponse | None:
        """Compute authoritative deterministic SLA risk + optional SYNTHETIC_DEMO ML score."""
        now_dt = datetime.now(UTC)
        cleaned = grievance_ref_or_id.strip()
        try:
            g_uuid = uuid.UUID(cleaned)
            where_ref = "g.id = %s"
            ref_param: Any = g_uuid
        except ValueError:
            where_ref = "UPPER(g.tracking_ref) = UPPER(%s)"
            ref_param = cleaned

        clauses = [where_ref]
        params: list[Any] = [ref_param]
        if pinned_department_id is not None:
            clauses.append("g.department_id = %s")
            params.append(pinned_department_id)
        if scope_mode == "selected_jurisdictions":
            clauses.append("g.jurisdiction_id = ANY(%s)")
            params.append([str(j) for j in allowed_jurisdiction_ids])

        with open_rls_transaction(actor_user_id, self._settings) as conn:
            row = conn.execute(
                f"""
                SELECT
                    g.id,
                    g.tracking_ref,
                    g.department_id,
                    d.source_department_id,
                    g.category_id,
                    cm.subcategory,
                    cm.sla_days,
                    g.priority,
                    g.status,
                    g.is_sensitive,
                    g.identity_hiding,
                    g.auto_resolution_allowed,
                    g.broad_taluka,
                    g.broad_locality,
                    g.created_at,
                    g.sla_due_at,
                    g.resolved_at,
                    g.policy_version
                FROM app.grievances g
                JOIN app.departments d ON d.id = g.department_id
                JOIN app.category_master cm ON cm.category_id = g.category_id
                WHERE {" AND ".join(clauses)}
                LIMIT 1
                """,
                params,
            ).fetchone()
            if row is None:
                return None

            hist_stats = load_category_historical_durations(
                conn,
                category_id=str(row[4]),
                department_id=row[2],
                priority=str(row[7] or ""),
            )

        det_pred = predict_sla_deadline_risk(
            submitted_at=row[14],
            sla_due_at=row[15],
            reference_now=now_dt,
            canonical_status=str(row[8]),
            resolved_at=row[16],
            historical_stats=hist_stats,
        )

        is_sens = bool(row[9])
        is_hide = bool(row[10])
        auto_ok = bool(row[11])
        policy_gate = self._build_policy_gate(
            is_sensitive=is_sens,
            identity_hiding=is_hide,
            auto_resolution_allowed=auto_ok,
        )

        missing_inputs: list[str] = []
        if not row[12]:
            missing_inputs.append("broad_location_taluka")
        if not row[13]:
            missing_inputs.append("broad_location_locality")
        if row[15] is None:
            missing_inputs.append("sla_due_at")

        # Never feed confidential grievance text into the demo model; tabular features only.
        artifact = self._load_artifact_if_valid()
        ml_record: PredictionRecord | None = None
        ml_status = "UNAVAILABLE"
        if artifact is not None:
            ml_status = "ENABLED_DEMO_ONLY"
            sla_days_val = float(row[6] or 0.0)
            if row[15] is not None and row[14] is not None:
                sla_days_val = max(
                    0.5,
                    round((row[15] - row[14]).total_seconds() / 86400.0, 2),
                )
            prob, band, reasons = artifact.predict_probability(
                category_id=str(row[4]),
                subcategory=str(row[5] or ""),
                department_code=str(row[3] or ""),
                taluka=str(row[12] or ""),
                locality=str(row[13] or ""),
                priority=str(row[7] or ""),
                sla_days=sla_days_val,
                submitted_at=row[14],
                complaint_text="",
            )
            ml_record = PredictionRecord(
                subject_ref=str(row[1]),
                prediction_type="sla_breach_probability",
                score=prob,
                risk_band=band,
                source_kind="SYNTHETIC_DEMO",
                model_name="sla_breach_classifier",
                model_version=artifact.model_version,
                label_version=artifact.label_version,
                policy_version=str(row[17] or "") or None,
                feature_schema_version="1",
                generated_at=now_dt.isoformat(),
                as_of=now_dt.isoformat(),
                sample_size=int(artifact.manifest.get("sample_size_completed_total", 0)),
                is_calibrated=artifact.is_calibrated,
                explanation_factors=reasons if include_reasons else [],
                evidence_refs=[str(row[1])],
                missing_inputs=missing_inputs,
                human_review_required=True,
                policy_gate_reasons=policy_gate.policy_gate_reasons,
                recommendation=(
                    "Mandatory human review required (protected category); do not auto-close."
                    if is_sens or is_hide or not auto_ok
                    else (
                        "Review current blocker, owner assignment, and live SLA clock."
                        if band in {"HIGH", "CRITICAL"}
                        else "Continue standard SLA monitoring with live case clock."
                    )
                ),
            )
        else:
            ml_status = f"DISABLED_FALLBACK:{self._artifact_error or 'UNAVAILABLE'}"

        return CaseRiskResponse(
            grievance_ref=str(row[1]),
            grievance_id=str(row[0]),
            department_code=str(row[3] or ""),
            category_id=str(row[4]),
            canonical_status=str(row[8]),
            as_of=now_dt.isoformat(),
            deterministic_sla=det_pred.model_dump(mode="json"),
            ml_prediction=ml_record,
            ml_status=ml_status,
            policy_gate=policy_gate,
        )

    def _load_synthetic_history_rows(
        self,
        *,
        department_code: str | None = None,
        category_id: str | None = None,
        window_days: int | None = None,
        taluka_filter: str | None = None,
    ) -> tuple[list[dict[str, Any]], int]:
        if not self._history_csv.exists():
            return [], 0
        dept_norm = department_code.strip().upper() if department_code else None
        cat_norm = category_id.strip().upper() if category_id else None
        taluka_norm = taluka_filter.strip().lower() if taluka_filter else None

        all_rows: list[dict[str, Any]] = []
        max_date: date | None = None
        sensitive_excluded = 0

        with self._history_csv.open("r", encoding="utf-8-sig", newline="") as fh:
            for row in csv.DictReader(fh):
                r_dept = (row.get("department_id") or "").strip().upper()
                if dept_norm and r_dept != dept_norm:
                    continue
                r_cat = (row.get("category_id") or "").strip().upper()
                if cat_norm and r_cat != cat_norm:
                    continue
                r_tal = (row.get("broad_location_taluka") or "").strip()
                if taluka_norm and taluka_norm not in r_tal.lower():
                    continue
                if _to_bool(row.get("sensitive")) or _to_bool(row.get("identity_hiding")):
                    sensitive_excluded += 1
                    continue
                sub_dt = _parse_iso_date(row.get("submission_date"))
                if sub_dt is None:
                    continue
                if max_date is None or sub_dt > max_date:
                    max_date = sub_dt
                all_rows.append({**row, "_sub_dt": sub_dt})

        if window_days is not None and max_date is not None:
            cutoff = max_date - timedelta(days=window_days)
            all_rows = [r for r in all_rows if r["_sub_dt"] >= cutoff]

        return all_rows, sensitive_excluded

    def get_hotspots(
        self,
        *,
        actor_user_id: uuid.UUID | None = None,
        department_code: str | None = None,
        category_id: str | None = None,
        window_days: int = 365,
        geography_scope: str = "authorized_scope",
        source_kind: SourceKind = "SYNTHETIC_DEMO",
        min_cell_threshold: int = DEFAULT_MIN_CELL_THRESHOLD,
        limit: int = 12,
    ) -> HotspotsResponse:
        """Compute k-suppressed hotspot buckets with strict LIVE vs SYNTHETIC_DEMO separation."""
        eff_k = max(SCOPED_OFFICER_MIN_CELL_THRESHOLD, min_cell_threshold)
        now_iso = _now_iso()
        taluka_filter = (
            geography_scope
            if geography_scope and geography_scope not in {"authorized_scope", "department_all"}
            else None
        )

        if source_kind == "LIVE_OPERATIONAL":
            if actor_user_id is None:
                return HotspotsResponse(
                    source_kind="LIVE_OPERATIONAL",
                    department_code=department_code,
                    category_id=category_id,
                    geography_scope=geography_scope,
                    window_days=window_days,
                    min_cell_threshold=eff_k,
                    as_of=now_iso,
                    limitations=["Authenticated officer context required for LIVE hotspots."],
                )
            clauses = [
                "g.is_sensitive = false",
                "g.identity_hiding = false",
                "g.created_at >= now() - make_interval(days => %s)",
            ]
            params: list[Any] = [window_days]
            if department_code:
                clauses.append("UPPER(d.source_department_id) = UPPER(%s)")
                params.append(department_code.strip())
            if category_id:
                clauses.append("UPPER(g.category_id) = UPPER(%s)")
                params.append(category_id.strip())
            if taluka_filter:
                clauses.append("LOWER(COALESCE(g.broad_taluka, '')) = LOWER(%s)")
                params.append(taluka_filter)
            with open_rls_transaction(actor_user_id, self._settings) as conn:
                rows = conn.execute(
                    f"""
                    SELECT
                        g.tracking_ref,
                        d.source_department_id,
                        g.category_id,
                        COALESCE(NULLIF(g.broad_taluka, ''), 'UNKNOWN_TALUKA'),
                        COALESCE(NULLIF(g.broad_locality, ''), 'UNKNOWN_LOCALITY'),
                        g.status,
                        g.sla_due_at,
                        g.resolved_at
                    FROM app.grievances g
                    JOIN app.departments d ON d.id = g.department_id
                    WHERE {" AND ".join(clauses)}
                    LIMIT 500
                    """,
                    params,
                ).fetchall()
            buckets: dict[tuple[str, str, str, str], list[tuple[Any, ...]]] = defaultdict(list)
            for r in rows:
                buckets[(str(r[1]), str(r[2]), str(r[3]), str(r[4]))].append(r)

            items: list[HotspotItem] = []
            suppressed = 0
            now_dt = datetime.now(UTC)
            for (d_code, c_id, tal, loc), grp in buckets.items():
                if len(grp) < eff_k:
                    suppressed += 1
                    continue
                overdue = sum(
                    1
                    for r in grp
                    if r[6] is not None
                    and (
                        (r[7] is not None and r[7] > r[6])
                        or (
                            r[7] is None
                            and str(r[5]) not in {"RESOLVED", "CLOSED"}
                            and now_dt > r[6]
                        )
                    )
                )
                items.append(
                    HotspotItem(
                        source_kind="LIVE_OPERATIONAL",
                        department_code=d_code,
                        category_id=c_id,
                        taluka=tal,
                        locality=loc,
                        window_days=window_days,
                        reported_count=len(grp),
                        distinct_incident_count=len(grp),
                        overdue_count=overdue,
                        recurrence_type="multi_report_same_window",
                        evidence_case_refs=[str(r[0]) for r in grp[:5]],
                        confidence_note=(
                            f"LIVE operational count (n={len(grp)} non-sensitive records); "
                            "verify field asset IDs before treating as repeat failure."
                        ),
                    )
                )
            items.sort(key=lambda h: (-h.overdue_count, -h.reported_count, h.locality))
            return HotspotsResponse(
                source_kind="LIVE_OPERATIONAL",
                department_code=department_code,
                category_id=category_id,
                geography_scope=geography_scope,
                window_days=window_days,
                min_cell_threshold=eff_k,
                suppressed_bucket_count=suppressed,
                total_records_considered=len(rows),
                as_of=now_iso,
                hotspots=items[:limit],
                limitations=[
                    "Sensitive and identity-hiding grievances are excluded from hotspot buckets.",
                    f"Small groups (< {eff_k} records) are suppressed.",
                    "Reported counts are not yet deduplicated against verified asset IDs.",
                ],
            )

        # SYNTHETIC_DEMO mode (explicitly isolated from live operational tables)
        syn_rows, sens_excluded = self._load_synthetic_history_rows(
            department_code=department_code,
            category_id=category_id,
            window_days=window_days,
            taluka_filter=taluka_filter,
        )
        syn_buckets: dict[tuple[str, str, str, str], list[dict[str, Any]]] = defaultdict(list)
        for r in syn_rows:
            key = (
                (r.get("department_id") or "").strip().upper(),
                (r.get("category_id") or "").strip().upper(),
                (r.get("broad_location_taluka") or "").strip() or "UNKNOWN_TALUKA",
                (r.get("broad_location_locality") or "").strip() or "UNKNOWN_LOCALITY",
            )
            syn_buckets[key].append(r)

        syn_items: list[HotspotItem] = []
        suppressed_syn = 0
        for (d_code, c_id, tal, loc), grp in syn_buckets.items():
            if len(grp) < eff_k:
                suppressed_syn += 1
                continue
            overdue = 0
            for r in grp:
                sub_dt = r["_sub_dt"]
                res_dt = _parse_iso_date(r.get("resolution_date"))
                sla_d = int(float(r.get("sla_days") or 0))
                if res_dt is not None and (res_dt - sub_dt).days > sla_d:
                    overdue += 1
            distinct_dates = len({r["_sub_dt"] for r in grp})
            rec_type = (
                "repeat_pattern_candidate" if distinct_dates >= 2 else "multi_report_same_window"
            )
            syn_items.append(
                HotspotItem(
                    source_kind="SYNTHETIC_DEMO",
                    department_code=d_code,
                    category_id=c_id,
                    taluka=tal,
                    locality=loc,
                    window_days=window_days,
                    reported_count=len(grp),
                    distinct_incident_count=len(grp),
                    overdue_count=overdue,
                    recurrence_type=rec_type,
                    evidence_case_refs=[str(r.get("grievance_id")) for r in grp[:5]],
                    confidence_note=(
                        "SYNTHETIC_DEMO broad locality cluster (no asset/road/pipe ID or "
                        "lat/lon in source CSV); cannot prove post-repair failure."
                    ),
                )
            )
        syn_items.sort(key=lambda h: (-h.overdue_count, -h.reported_count, h.taluka, h.locality))
        return HotspotsResponse(
            source_kind="SYNTHETIC_DEMO",
            department_code=department_code,
            category_id=category_id,
            geography_scope=geography_scope,
            window_days=window_days,
            min_cell_threshold=eff_k,
            suppressed_bucket_count=suppressed_syn,
            total_records_considered=len(syn_rows),
            sensitive_records_excluded=sens_excluded,
            as_of=now_iso,
            hotspots=syn_items[:limit],
            limitations=[
                "SYNTHETIC_DEMO data from mock_grievance_history.csv — NOT live Nanded incidents.",
                "Sensitive and identity-hiding rows are excluded from hotspot aggregation.",
                f"Small groups (< {eff_k} records) are suppressed.",
                "No verified asset IDs or coordinates exist in the synthetic CSV.",
            ],
        )

    def get_department_demand(
        self,
        *,
        department_code: str,
        horizon_days: int = 14,
        geography_scope: str = "department_all",
        source_kind: SourceKind = "SYNTHETIC_DEMO",
        actor_user_id: uuid.UUID | None = None,
    ) -> DepartmentDemandResponse:
        """Return descriptive volume or explicit INSUFFICIENT_DATA — never fabricates forecasts."""
        now_iso = _now_iso()
        dept_norm = department_code.strip().upper()
        taluka_filter = (
            geography_scope
            if geography_scope and geography_scope not in {"authorized_scope", "department_all"}
            else None
        )

        if source_kind == "LIVE_OPERATIONAL":
            open_count: int | None = None
            weekly_counts: Counter[str] = Counter()
            total = 0
            if actor_user_id is not None:
                with open_rls_transaction(actor_user_id, self._settings) as conn:
                    rows = conn.execute(
                        """
                        SELECT g.created_at, g.status
                        FROM app.grievances g
                        JOIN app.departments d ON d.id = g.department_id
                        WHERE UPPER(d.source_department_id) = UPPER(%s)
                          AND g.is_sensitive = false
                          AND g.identity_hiding = false
                        """,
                        (dept_norm,),
                    ).fetchall()
                total = len(rows)
                open_count = sum(1 for r in rows if str(r[1]).upper() not in {"RESOLVED", "CLOSED"})
                for r in rows:
                    if r[0] is not None:
                        weekly_counts[_iso_week_start(r[0].date())] += 1
            pts = [
                WeeklyVolumePoint(week_start=wk, count=cnt)
                for wk, cnt in sorted(weekly_counts.items())[-12:]
            ]
            return DepartmentDemandResponse(
                source_kind="LIVE_OPERATIONAL",
                department_code=dept_norm,
                geography_scope=geography_scope,
                horizon_days=horizon_days,
                status="INSUFFICIENT_DATA",
                forecast_supported=False,
                observed_record_count=total,
                complete_weeks_observed=len(weekly_counts),
                min_weeks_required=MIN_DEMAND_WEEKS,
                min_records_required=MIN_DEMAND_RECORDS,
                weekly_history=pts,
                live_open_backlog_count=open_count,
                as_of=now_iso,
                explanation=(
                    f"INSUFFICIENT_DATA for demand forecasting: only {total} non-sensitive live "
                    f"record(s) across {len(weekly_counts)} week(s) (requires >= "
                    f"{MIN_DEMAND_RECORDS} records and >= {MIN_DEMAND_WEEKS} complete weeks)."
                ),
                limitations=[
                    "Time-series demand forecasting is deferred until sufficient live history.",
                    "Do not blend synthetic demo history with live operational backlog.",
                ],
            )

        syn_rows, _ = self._load_synthetic_history_rows(
            department_code=dept_norm,
            taluka_filter=taluka_filter,
        )
        syn_weekly: Counter[str] = Counter(_iso_week_start(r["_sub_dt"]) for r in syn_rows)
        pts = [
            WeeklyVolumePoint(week_start=wk, count=cnt)
            for wk, cnt in sorted(syn_weekly.items())[-12:]
        ]
        n_rows = len(syn_rows)
        n_weeks = len(syn_weekly)
        is_nanded = (taluka_filter or "").lower() == "nanded"
        return DepartmentDemandResponse(
            source_kind="SYNTHETIC_DEMO",
            department_code=dept_norm,
            geography_scope=geography_scope,
            horizon_days=horizon_days,
            status="INSUFFICIENT_DATA",
            forecast_supported=False,
            observed_record_count=n_rows,
            complete_weeks_observed=n_weeks,
            min_weeks_required=MIN_DEMAND_WEEKS,
            min_records_required=MIN_DEMAND_RECORDS,
            weekly_history=pts,
            as_of=now_iso,
            explanation=(
                f"INSUFFICIENT_DATA: {dept_norm} in SYNTHETIC_DEMO has {n_rows} non-sensitive "
                f"record(s) across {n_weeks} week(s)"
                + (
                    " (Nanded-only subset is far too small for ward-level forecasting)"
                    if is_nanded
                    else ""
                )
                + f". Minimum threshold for time-series forecasting is {MIN_DEMAND_RECORDS} "
                f"records and {MIN_DEMAND_WEEKS} complete weeks."
            ),
            limitations=[
                "SYNTHETIC_DEMO only — NOT a live Nanded demand forecast.",
                "Only 35 of 800 total synthetic rows belong to Nanded taluka.",
                "Descriptive weekly history is returned instead of a fabricated forecast.",
            ],
        )

    def get_preventive_recommendations(
        self,
        *,
        actor_user_id: uuid.UUID | None = None,
        department_code: str | None = None,
        geography_scope: str = "authorized_scope",
        source_kind: SourceKind = "SYNTHETIC_DEMO",
        limit: int = 8,
    ) -> PreventiveRecommendationsResponse:
        """Return read-only candidate inspection proposals grounded in hotspot/recurrence counts."""
        hotspots = self.get_hotspots(
            actor_user_id=actor_user_id,
            department_code=department_code,
            window_days=1095 if source_kind == "SYNTHETIC_DEMO" else 365,
            geography_scope=geography_scope,
            source_kind=source_kind,
            min_cell_threshold=SCOPED_OFFICER_MIN_CELL_THRESHOLD,
            limit=limit,
        )
        recs: list[PreventiveRecommendationItem] = []
        for idx, h in enumerate(hotspots.hotspots[:limit], start=1):
            rec_id = hashlib.sha256(
                f"{h.source_kind}:{h.department_code}:{h.category_id}:{h.taluka}:{h.locality}".encode()
            ).hexdigest()[:12]
            recs.append(
                PreventiveRecommendationItem(
                    recommendation_id=f"prev-{idx}-{rec_id}",
                    source_kind=h.source_kind,
                    department_code=h.department_code,
                    category_id=h.category_id,
                    taluka=h.taluka,
                    locality=h.locality,
                    recommendation_type=(
                        "recurrence_root_cause_check"
                        if h.recurrence_type == "repeat_pattern_candidate"
                        else "preventive_inspection_candidate"
                    ),
                    confidence_level="LOW" if h.source_kind == "SYNTHETIC_DEMO" else "MODERATE",
                    evidence_case_refs=h.evidence_case_refs,
                    reported_count=h.reported_count,
                    distinct_incident_count=h.distinct_incident_count,
                    overdue_count=h.overdue_count,
                    rationale=(
                        f"Consider officer-reviewed preventive inspection for {h.category_id} "
                        f"in {h.locality}, {h.taluka} ({h.reported_count} report(s), "
                        f"{h.overdue_count} exceeding SLA window)."
                    ),
                    uncertainty_note=h.confidence_note,
                )
            )
        return PreventiveRecommendationsResponse(
            source_kind=source_kind,
            department_code=department_code,
            geography_scope=geography_scope,
            as_of=_now_iso(),
            recommendations=recs,
            limitations=[
                "Read-only candidate recommendations; zero work orders or dispatches executed.",
                *hotspots.limitations,
            ],
        )

    def _inspect_extra_model(
        self,
        subdir: str,
        *,
        fallback_name: str,
        fallback_type: str,
    ) -> ModelHealthItem:
        model_dir = DEFAULT_ARTIFACTS_ROOT / subdir
        manifest_path = model_dir / "manifest.json"
        if not manifest_path.exists():
            return ModelHealthItem(
                model_name=fallback_name,
                model_version="unavailable",
                model_type=fallback_type,
                source_kind="SYNTHETIC_DEMO",
                status="DISABLED_NOT_TRAINED",
                checksum_verified=False,
                is_ml_model=True,
                enabled_in_demo=False,
                enabled_for_production=False,
                limitations=[f"Artifact directory {subdir} not found."],
            )
        try:
            manifest = json.loads(manifest_path.read_text(encoding="utf-8"))
            art_file = model_dir / str(manifest.get("artifact_file") or "model.joblib")
            expected = str(manifest.get("artifact_sha256") or "").strip().lower()
            verified = (
                art_file.exists() and bool(expected) and _sha256_file(art_file).lower() == expected
            )
        except (OSError, json.JSONDecodeError):
            return ModelHealthItem(
                model_name=fallback_name,
                model_version="unavailable",
                model_type=fallback_type,
                source_kind="SYNTHETIC_DEMO",
                status="DISABLED_INVALID_ARTIFACT",
                checksum_verified=False,
                is_ml_model=True,
                enabled_in_demo=False,
                enabled_for_production=False,
                limitations=[f"Manifest/checksum invalid for {subdir}."],
            )
        return ModelHealthItem(
            model_name=str(manifest.get("model_name") or fallback_name),
            model_version=str(manifest.get("model_version") or "unknown"),
            model_type=fallback_type,
            source_kind="SYNTHETIC_DEMO",
            status="ENABLED_DEMO_ONLY" if verified else "DISABLED_INVALID_ARTIFACT",
            checksum_verified=verified,
            is_ml_model=True,
            is_calibrated=bool(manifest.get("is_calibrated", False)),
            enabled_in_demo=verified and bool(manifest.get("enabled_in_demo", False)),
            enabled_for_production=False,
            trained_at=str(manifest.get("trained_at") or ""),
            label_version=str(manifest.get("label_version") or ""),
            sample_size_train=int(manifest.get("sample_size_train", 0)),
            sample_size_validation=int(manifest.get("sample_size_validation", 0)),
            sample_size_test=int(manifest.get("sample_size_test", 0)),
            sample_size_completed_total=int(
                manifest.get("total_rows_used")
                or manifest.get("sample_size_completed_total")
                or (
                    int(manifest.get("sample_size_train", 0))
                    + int(manifest.get("sample_size_validation", 0))
                    + int(manifest.get("sample_size_test", 0))
                )
            ),
            metrics_summary=dict(manifest.get("metrics_summary") or {}),
            baselines_summary=dict(manifest.get("baselines_summary") or {}),
            limitations=list(manifest.get("limitations") or []),
        )

    def get_model_health(self, *, model_name: str | None = None) -> ModelsHealthResponse:
        """Return exact provenance, checksum verification, metrics, and release-gate status."""
        artifact = self._load_artifact_if_valid()
        ml_item = (
            ModelHealthItem(
                model_name="sla_breach_classifier",
                model_version=artifact.model_version,
                model_type=(
                    "scikit-learn suite winner "
                    f"({artifact.manifest.get('selected_candidate', 'logreg')})"
                ),
                source_kind="SYNTHETIC_DEMO",
                status="ENABLED_DEMO_ONLY",
                checksum_verified=artifact.checksum_verified,
                is_ml_model=True,
                is_calibrated=artifact.is_calibrated,
                enabled_in_demo=True,
                enabled_for_production=False,
                trained_at=str(artifact.manifest.get("trained_at") or ""),
                label_version=artifact.label_version,
                sample_size_train=int(artifact.manifest.get("sample_size_train", 0)),
                sample_size_validation=int(artifact.manifest.get("sample_size_validation", 0)),
                sample_size_test=int(artifact.manifest.get("sample_size_test", 0)),
                sample_size_completed_total=int(
                    artifact.manifest.get("sample_size_completed_total", 0)
                ),
                sample_size_open_excluded=int(
                    artifact.manifest.get("sample_size_open_excluded", 0)
                ),
                metrics_summary=dict(artifact.manifest.get("metrics_summary") or {}),
                baselines_summary=dict(artifact.manifest.get("baselines_summary") or {}),
                limitations=list(artifact.manifest.get("limitations") or []),
            )
            if artifact is not None
            else ModelHealthItem(
                model_name="sla_breach_classifier",
                model_version="unavailable",
                model_type="scikit-learn LogisticRegression (optional extra)",
                source_kind="SYNTHETIC_DEMO",
                status="DISABLED_INVALID_ARTIFACT"
                if self._artifact_error in {"MODEL_CHECKSUM_MISMATCH", "MODEL_BUNDLE_INVALID"}
                else "DISABLED_NOT_TRAINED",
                checksum_verified=False,
                is_ml_model=True,
                enabled_in_demo=False,
                enabled_for_production=False,
                limitations=[
                    f"Artifact unavailable ({self._artifact_error}); deterministic SLA fallback active."
                ],
            )
        )

        cat_item = self._inspect_extra_model(
            "category_dept_demo_v1",
            fallback_name="category_department_classifier",
            fallback_type=(
                "scikit-learn TfidfVectorizer + LogisticRegression (24,800 V1-V4 rows, 60 categories)"
            ),
        )
        dur_item = self._inspect_extra_model(
            "resolution_days_demo_v1",
            fallback_name="resolution_duration_regressor",
            fallback_type="scikit-learn GradientBoostingRegressor (496 completed V1 rows)",
        )

        det_item = ModelHealthItem(
            model_name="deterministic_sla_risk",
            model_version="sla-risk-statistical-v1",
            model_type="Transparent percentile & SLA-clock rule estimator (NOT ML)",
            source_kind="LIVE_OPERATIONAL",
            status="ACTIVE_DETERMINISTIC",
            checksum_verified=True,
            is_ml_model=False,
            is_calibrated=False,
            enabled_in_demo=True,
            enabled_for_production=True,
            limitations=[
                "Explicitly rule-based/statistical (is_ml_model=False); authoritative baseline.",
            ],
        )

        demand_item = ModelHealthItem(
            model_name="department_demand_forecast",
            model_version="demand-rule-insufficient-data-v1",
            model_type="Time-series volume forecast (deferred)",
            source_kind="SYNTHETIC_DEMO",
            status="DEFERRED_INSUFFICIENT_DATA",
            checksum_verified=False,
            is_ml_model=False,
            enabled_in_demo=False,
            enabled_for_production=False,
            limitations=[
                "Deferred: only 35 Nanded-taluka rows exist in the 800-row synthetic CSV.",
                "Returns INSUFFICIENT_DATA with descriptive weekly counts instead of guessing.",
            ],
        )

        models = [ml_item, cat_item, dur_item, det_item, demand_item]
        if model_name:
            target = model_name.strip().lower()
            models = [m for m in models if target in m.model_name.lower()]

        return ModelsHealthResponse(
            as_of=_now_iso(),
            active_release_gate="DEMO_ONLY_PRODUCTION_DISABLED",
            models=models,
            supported_predictions=[
                "Case-level SLA breach probability (sla-breach-suite-demo-v2 SYNTHETIC_DEMO + authoritative deterministic SLA clock)",
                "Category & department suggestion across 60 categories (category-dept-tfidf-demo-v1 trained on all 24,800 V1-V4 rows; policy master overrides routing)",
                "Expected resolution duration estimate (resolution-days-demo-v1 on 496 completed rows; advisory only)",
                "Hotspot / recurring locality-category aggregations (k-suppressed, sensitive-excluded rules)",
                "Preventive inspection candidate recommendations (read-only, human-reviewed)",
                "Department backlog & load pressure (live deterministic counts)",
                "Same-incident grouping (existing structural matcher, non-merging)",
            ],
            deferred_predictions=[
                "Time-series weekly demand forecast (INSUFFICIENT_DATA on current 35-row Nanded synthetic sample)",
                "Photo fraud / anti-spoofing ML classifier (no image evidence in source CSVs)",
                "Contractor performance ML model (synthetic contractor workbook has 18 sample rows/sheet only)",
            ],
        )


def build_predictive_intelligence_service(
    settings: Settings | None = None,
) -> PredictiveIntelligenceService:
    return PredictiveIntelligenceService(settings=settings)
