"""Reproducible training & evaluation pipeline for the experimental SLA-breach classifier.

Follows the HackFusion Predictive Intelligence implementation brief strictly:
- Reads unchanged files in `data/source/` (never modifies source CSVs).
- Uses ONLY the completed V1 history rows (`Resolved` / `Closed`, n=496) for supervised labels.
- Keeps all unresolved/open rows (n=304) strictly out of training/evaluation labels.
- Excludes all post-resolution leakage columns (`resolution_date`, `resolution_text`,
  `citizen_feedback`, `status`, `resolution_actor`, `ai_auto_closed`, `data_origin`) and
  protected policy columns (`sensitive`, `identity_hiding`) from model features.
- Performs a leak-free chronological split grouped by normalized `complaint_text` so identical
  template strings cannot span train/val/test partitions.
- Evaluates candidate models against (a) majority baseline, (b) shrunk category/department
  historical breach-rate baseline, and (c) deterministic SLA risk estimator baseline.
- Writes derived splits, evaluation JSON, and model artifacts outside git under
  `data/processed/ml_artifacts/sla_breach_demo_v1/`.

Usage (from repo root):
  backend/.venv/Scripts/python.exe backend/scripts/ml/train_sla_breach.py
"""

from __future__ import annotations

import csv
import hashlib
import json
import math
import platform
import sys
from collections import Counter, defaultdict
from datetime import UTC, date, datetime
from pathlib import Path
from typing import Any

REPO_ROOT = Path(__file__).resolve().parents[3]
BACKEND_DIR = REPO_ROOT / "backend"
if str(BACKEND_DIR) not in sys.path:
    sys.path.insert(0, str(BACKEND_DIR))

import joblib  # noqa: E402
import numpy as np  # noqa: E402
import scipy  # noqa: E402
import sklearn  # noqa: E402
from sklearn.compose import ColumnTransformer  # noqa: E402
from sklearn.dummy import DummyClassifier  # noqa: E402
from sklearn.feature_extraction.text import TfidfVectorizer  # noqa: E402
from sklearn.linear_model import LogisticRegression  # noqa: E402
from sklearn.metrics import (  # noqa: E402
    accuracy_score,
    average_precision_score,
    brier_score_loss,
    confusion_matrix,
    f1_score,
    precision_score,
    recall_score,
    roc_auc_score,
)
from sklearn.pipeline import Pipeline  # noqa: E402
from sklearn.preprocessing import OneHotEncoder, StandardScaler  # noqa: E402

from app.features.sla.risk import (  # noqa: E402
    compute_duration_stats,
    predict_sla_deadline_risk,
)

SOURCE_DIR = REPO_ROOT / "data" / "source"
HISTORY_CSV = SOURCE_DIR / "mock_grievance_history.csv"
CATEGORY_CSV = SOURCE_DIR / "grievance_category_master.csv"
DEPARTMENT_CSV = SOURCE_DIR / "department_directory.csv"

ARTIFACT_DIR = REPO_ROOT / "data" / "processed" / "ml_artifacts" / "sla_breach_demo_v1"
SPLITS_DIR = REPO_ROOT / "data" / "processed" / "ml_splits"

MODEL_NAME = "sla_breach_classifier"
MODEL_VERSION = "sla-breach-logreg-demo-v1"
LABEL_VERSION = "calendar_days_approx_v1"
FEATURE_SCHEMA_VERSION = "1"
SOURCE_KIND = "SYNTHETIC_DEMO"

CATEGORICAL_FEATURES = [
    "category_id",
    "subcategory",
    "department_id",
    "broad_location_taluka",
    "broad_location_locality",
    "priority",
    "submission_weekday",
    "submission_month",
    "submission_season",
]
NUMERIC_FEATURES = ["sla_days"]
TEXT_FEATURE = "complaint_text"

FORBIDDEN_LEAKAGE_FIELDS = frozenset(
    {
        "resolution_date",
        "resolution_text",
        "citizen_feedback",
        "status",
        "resolution_actor",
        "ai_auto_closed",
        "data_origin",
        "sensitive",
        "identity_hiding",
    }
)


def sha256_file(path: Path) -> str:
    return hashlib.sha256(path.read_bytes()).hexdigest()


def _parse_date(raw: str | None) -> date | None:
    s = (raw or "").strip()
    if not s:
        return None
    return date.fromisoformat(s[:10])


def _season_for_month(month: int) -> str:
    # Maharashtra broad seasons (descriptive calendar bucket, not official IMD classification)
    if month in {6, 7, 8, 9}:
        return "monsoon"
    if month in {10, 11, 12, 1, 2}:
        return "post_monsoon_winter"
    return "summer"


def _normalize_text(text: str) -> str:
    return " ".join((text or "").strip().lower().split())


def load_and_validate_sources() -> tuple[list[dict[str, Any]], dict[str, Any]]:
    """Validate CSV schemas, row counts, unique IDs, referential joins, and SHA-256 hashes."""
    for req in (HISTORY_CSV, CATEGORY_CSV, DEPARTMENT_CSV):
        if not req.exists():
            raise FileNotFoundError(f"Required source file missing: {req}")

    with CATEGORY_CSV.open("r", encoding="utf-8-sig", newline="") as fh:
        categories = list(csv.DictReader(fh))
    with DEPARTMENT_CSV.open("r", encoding="utf-8-sig", newline="") as fh:
        departments = list(csv.DictReader(fh))
    with HISTORY_CSV.open("r", encoding="utf-8-sig", newline="") as fh:
        history = list(csv.DictReader(fh))

    cat_ids = {r["category_id"].strip() for r in categories}
    dept_ids = {r["department_id"].strip() for r in departments}
    hist_ids = [r["grievance_id"].strip() for r in history]

    if len(hist_ids) != len(set(hist_ids)):
        raise ValueError("Duplicate grievance_id detected in mock_grievance_history.csv")

    orphan_cats = sum(1 for r in history if r["category_id"].strip() not in cat_ids)
    orphan_depts = sum(1 for r in history if r["department_id"].strip() not in dept_ids)
    non_real_contacts = sum(
        1 for r in departments if str(r.get("is_real_contact", "")).strip().lower() == "false"
    )

    completed_rows: list[dict[str, Any]] = []
    excluded_open = 0
    invalid_dates = 0
    sensitive_count = 0
    sensitive_ai_closed = 0
    nanded_count = 0
    text_counts: Counter[str] = Counter()

    for r in history:
        status = (r.get("status") or "").strip()
        is_sens = str(r.get("sensitive") or "").strip().lower() == "true"
        is_hide = str(r.get("identity_hiding") or "").strip().lower() == "true"
        ai_closed = str(r.get("ai_auto_closed") or "").strip().lower() == "true"
        if is_sens or is_hide:
            sensitive_count += 1
            if ai_closed:
                sensitive_ai_closed += 1
        if (r.get("broad_location_taluka") or "").strip().lower() == "nanded":
            nanded_count += 1
        text_counts[_normalize_text(r.get("complaint_text") or "")] += 1

        if status not in {"Resolved", "Closed"}:
            excluded_open += 1
            continue

        sub_dt = _parse_date(r.get("submission_date"))
        res_dt = _parse_date(r.get("resolution_date"))
        if sub_dt is None or res_dt is None or res_dt < sub_dt:
            invalid_dates += 1
            continue

        sla_days = int(float(r["sla_days"]))
        duration_days = (res_dt - sub_dt).days
        breach = 1 if duration_days > sla_days else 0

        completed_rows.append(
            {
                "grievance_id": r["grievance_id"].strip(),
                "submission_date": sub_dt.isoformat(),
                "duration_days": duration_days,
                "sla_breach_demo": breach,
                # Allowed as-of-submission features ONLY:
                "category_id": (r.get("category_id") or "").strip(),
                "subcategory": (r.get("subcategory") or "").strip(),
                "department_id": (r.get("department_id") or "").strip(),
                "broad_location_taluka": (r.get("broad_location_taluka") or "").strip(),
                "broad_location_locality": (r.get("broad_location_locality") or "").strip(),
                "priority": (r.get("priority") or "").strip().upper(),
                "sla_days": float(sla_days),
                "submission_weekday": str(sub_dt.weekday()),
                "submission_month": str(sub_dt.month),
                "submission_season": _season_for_month(sub_dt.month),
                "complaint_text": (r.get("complaint_text") or "").strip(),
                "text_group": hashlib.sha256(
                    _normalize_text(r.get("complaint_text") or "").encode("utf-8")
                ).hexdigest()[:16],
                # Metadata used ONLY for audits & subgroup coverage (NOT model features):
                "_is_sensitive_policy": is_sens or is_hide,
            }
        )

    repeated_rows = sum(c for c in text_counts.values() if c > 1)
    repeated_groups = sum(1 for c in text_counts.values() if c > 1)
    durations_sorted = sorted(r["duration_days"] for r in completed_rows)
    breach_count = sum(r["sla_breach_demo"] for r in completed_rows)

    def _pct(vals: list[int], q: float) -> float:
        pos = (len(vals) - 1) * q
        lo = math.floor(pos)
        hi = math.ceil(pos)
        if lo == hi:
            return float(vals[lo])
        return round(vals[lo] * (1.0 - (pos - lo)) + vals[hi] * (pos - lo), 2)

    audit = {
        "source_hashes": {
            "mock_grievance_history.csv": sha256_file(HISTORY_CSV),
            "grievance_category_master.csv": sha256_file(CATEGORY_CSV),
            "department_directory.csv": sha256_file(DEPARTMENT_CSV),
        },
        "row_counts": {
            "history_total": len(history),
            "category_master": len(categories),
            "department_directory": len(departments),
            "completed_labeled": len(completed_rows),
            "excluded_open_unlabeled": excluded_open,
            "excluded_invalid_dates": invalid_dates,
        },
        "integrity_checks": {
            "unique_grievance_ids": True,
            "orphan_category_ids": orphan_cats,
            "orphan_department_ids": orphan_depts,
            "non_real_department_contacts": non_real_contacts,
            "sensitive_or_identity_hidden_rows": sensitive_count,
            "sensitive_ai_auto_closed": sensitive_ai_closed,
        },
        "distribution": {
            "unique_complaint_texts": len(text_counts),
            "repeated_text_groups": repeated_groups,
            "rows_in_repeated_text_groups": repeated_rows,
            "nanded_taluka_rows_total": nanded_count,
            "breach_positive_count": breach_count,
            "breach_negative_count": len(completed_rows) - breach_count,
            "breach_rate": round(breach_count / max(1, len(completed_rows)), 4),
            "duration_days_median": _pct(durations_sorted, 0.5),
            "duration_days_p75": _pct(durations_sorted, 0.75),
            "duration_days_p90": _pct(durations_sorted, 0.90),
            "duration_days_mean": round(sum(durations_sorted) / max(1, len(durations_sorted)), 2),
        },
    }
    if orphan_cats or orphan_depts:
        raise ValueError("Referential integrity check failed on source CSV joins.")
    if sensitive_ai_closed != 0:
        raise ValueError("Policy invariant violated: sensitive case marked ai_auto_closed.")

    return completed_rows, audit


def split_chronological_grouped(
    rows: list[dict[str, Any]],
    *,
    train_frac: float = 0.60,
    val_frac: float = 0.20,
) -> tuple[list[dict[str, Any]], list[dict[str, Any]], list[dict[str, Any]], dict[str, Any]]:
    """Chronological split grouped by normalized complaint_text to prevent template leakage."""
    groups: dict[str, list[dict[str, Any]]] = defaultdict(list)
    for row in rows:
        groups[row["text_group"]].append(row)

    ordered_groups = sorted(
        groups.items(),
        key=lambda kv: (
            min(r["submission_date"] for r in kv[1]),
            max(r["grievance_id"] for r in kv[1]),
        ),
    )

    total = len(rows)
    train_target = int(total * train_frac)
    val_target = int(total * (train_frac + val_frac))

    train: list[dict[str, Any]] = []
    val: list[dict[str, Any]] = []
    test: list[dict[str, Any]] = []
    cursor = 0
    for _gkey, grp_rows in ordered_groups:
        grp_sorted = sorted(grp_rows, key=lambda r: (r["submission_date"], r["grievance_id"]))
        if cursor < train_target:
            train.extend(grp_sorted)
        elif cursor < val_target:
            val.extend(grp_sorted)
        else:
            test.extend(grp_sorted)
        cursor += len(grp_sorted)

    train_groups = {r["text_group"] for r in train}
    val_groups = {r["text_group"] for r in val}
    test_groups = {r["text_group"] for r in test}
    overlap = (
        len(train_groups & val_groups)
        + len(train_groups & test_groups)
        + len(val_groups & test_groups)
    )
    if overlap != 0:
        raise RuntimeError(f"Leakage detected: {overlap} overlapping text_group(s) across splits.")

    summary = {
        "strategy": "chronological_by_group_earliest_submission_date",
        "group_overlap_count": overlap,
        "train": {
            "count": len(train),
            "positive_rate": round(sum(r["sla_breach_demo"] for r in train) / len(train), 4),
            "min_date": min(r["submission_date"] for r in train),
            "max_date": max(r["submission_date"] for r in train),
        },
        "validation": {
            "count": len(val),
            "positive_rate": round(sum(r["sla_breach_demo"] for r in val) / len(val), 4),
            "min_date": min(r["submission_date"] for r in val),
            "max_date": max(r["submission_date"] for r in val),
        },
        "test": {
            "count": len(test),
            "positive_rate": round(sum(r["sla_breach_demo"] for r in test) / len(test), 4),
            "min_date": min(r["submission_date"] for r in test),
            "max_date": max(r["submission_date"] for r in test),
        },
    }
    return train, val, test, summary


def build_feature_rows(rows: list[dict[str, Any]]) -> list[dict[str, Any]]:
    """Project strictly allowed as-of-submission features; assert zero leakage columns."""
    out: list[dict[str, Any]] = []
    allowed_set = set(CATEGORICAL_FEATURES) | set(NUMERIC_FEATURES) | {TEXT_FEATURE}
    if allowed_set & FORBIDDEN_LEAKAGE_FIELDS:
        raise RuntimeError("Feature allowlist intersects forbidden leakage columns.")
    for r in rows:
        item = {k: r[k] for k in CATEGORICAL_FEATURES}
        item["sla_days"] = float(r["sla_days"])
        item[TEXT_FEATURE] = str(r[TEXT_FEATURE])
        out.append(item)
    return out


def _to_matrix_dict(feature_rows: list[dict[str, Any]]) -> dict[str, list[Any]]:
    cols: dict[str, list[Any]] = {}
    for k in CATEGORICAL_FEATURES + NUMERIC_FEATURES + [TEXT_FEATURE]:
        cols[k] = [r[k] for r in feature_rows]
    return cols


def make_tabular_array(rows: list[dict[str, Any]]) -> Any:
    """Return a structured list-of-lists compatible with ColumnTransformer without pandas."""
    # ColumnTransformer supports numpy object arrays via integer column indices.
    cols = CATEGORICAL_FEATURES + NUMERIC_FEATURES + [TEXT_FEATURE]
    data = []
    for r in rows:
        data.append([r[c] for c in cols])
    return np.array(data, dtype=object)


def _calibration_bins(y_true: np.ndarray, y_prob: np.ndarray, n_bins: int = 5) -> list[dict]:
    bins: list[dict[str, Any]] = []
    edges = np.linspace(0.0, 1.0, n_bins + 1)
    for i in range(n_bins):
        lo, hi = float(edges[i]), float(edges[i + 1])
        mask = (y_prob >= lo) & (y_prob < hi if i < n_bins - 1 else y_prob <= hi)
        cnt = int(np.sum(mask))
        if cnt == 0:
            continue
        bins.append(
            {
                "bin_low": round(lo, 2),
                "bin_high": round(hi, 2),
                "count": cnt,
                "mean_predicted_prob": round(float(np.mean(y_prob[mask])), 4),
                "observed_breach_rate": round(float(np.mean(y_true[mask])), 4),
            }
        )
    return bins


def compute_metrics(
    y_true: np.ndarray,
    y_prob: np.ndarray,
    *,
    threshold: float,
) -> dict[str, Any]:
    y_pred = (y_prob >= threshold).astype(int)
    tn, fp, fn, tp = confusion_matrix(y_true, y_pred, labels=[0, 1]).ravel()
    roc_auc = float(roc_auc_score(y_true, y_prob)) if len(np.unique(y_true)) > 1 else None
    pr_auc = float(average_precision_score(y_true, y_prob)) if len(np.unique(y_true)) > 1 else None
    return {
        "threshold": round(threshold, 3),
        "sample_size": int(len(y_true)),
        "pr_auc": round(pr_auc, 4) if pr_auc is not None else None,
        "roc_auc": round(roc_auc, 4) if roc_auc is not None else None,
        "brier_score": round(float(brier_score_loss(y_true, y_prob)), 4),
        "precision": round(float(precision_score(y_true, y_pred, zero_division=0)), 4),
        "recall": round(float(recall_score(y_true, y_pred, zero_division=0)), 4),
        "f1": round(float(f1_score(y_true, y_pred, zero_division=0)), 4),
        "accuracy_secondary": round(float(accuracy_score(y_true, y_pred)), 4),
        "alert_rate": round(float(np.mean(y_pred)), 4),
        "confusion_matrix": {"tn": int(tn), "fp": int(fp), "fn": int(fn), "tp": int(tp)},
        "calibration_bins": _calibration_bins(y_true, y_prob, n_bins=5),
    }


def select_threshold_on_validation(y_val: np.ndarray, p_val: np.ndarray) -> float:
    """Choose an officer-workflow threshold balancing recall vs alert burden."""
    best_thr = 0.50
    best_score = -1.0
    for thr in np.linspace(0.35, 0.80, 19):
        y_pred = (p_val >= thr).astype(int)
        f1 = float(f1_score(y_val, y_pred, zero_division=0))
        rec = float(recall_score(y_val, y_pred, zero_division=0))
        # Favour higher recall slightly while penalising trivial always-alert behaviour.
        alert_rate = float(np.mean(y_pred))
        score = 0.65 * f1 + 0.35 * rec - (0.08 if alert_rate > 0.90 else 0.0)
        if score > best_score:
            best_score = score
            best_thr = float(thr)
    return round(best_thr, 3)


def fit_shrunk_rate_baseline(
    train_rows: list[dict[str, Any]], *, shrinkage_m: float = 5.0
) -> dict[str, Any]:
    global_rate = sum(r["sla_breach_demo"] for r in train_rows) / max(1, len(train_rows))
    cat_stats: dict[str, list[int]] = defaultdict(list)
    dept_stats: dict[str, list[int]] = defaultdict(list)
    for r in train_rows:
        cat_stats[r["category_id"]].append(r["sla_breach_demo"])
        dept_stats[r["department_id"]].append(r["sla_breach_demo"])
    cat_rates = {
        k: (sum(v) + shrinkage_m * global_rate) / (len(v) + shrinkage_m)
        for k, v in cat_stats.items()
    }
    dept_rates = {
        k: (sum(v) + shrinkage_m * global_rate) / (len(v) + shrinkage_m)
        for k, v in dept_stats.items()
    }
    return {
        "global_rate": global_rate,
        "shrinkage_m": shrinkage_m,
        "cat_rates": cat_rates,
        "dept_rates": dept_rates,
    }


def predict_shrunk_rate_baseline(model: dict[str, Any], rows: list[dict[str, Any]]) -> np.ndarray:
    probs = []
    for r in rows:
        if r["category_id"] in model["cat_rates"]:
            probs.append(model["cat_rates"][r["category_id"]])
        elif r["department_id"] in model["dept_rates"]:
            probs.append(model["dept_rates"][r["department_id"]])
        else:
            probs.append(model["global_rate"])
    return np.array(probs, dtype=float)


def evaluate_deterministic_sla_baseline(
    train_rows: list[dict[str, Any]], test_rows: list[dict[str, Any]]
) -> dict[str, Any]:
    """Evaluate existing `sla/risk.py` at intake (age=0) using train-only historical durations."""
    cat_durs: dict[str, list[float]] = defaultdict(list)
    for r in train_rows:
        cat_durs[r["category_id"]].append(float(r["duration_days"]) * 24.0)

    preds = []
    y_true = np.array([r["sla_breach_demo"] for r in test_rows], dtype=int)
    for r in test_rows:
        stats = compute_duration_stats(cat_durs.get(r["category_id"], []))
        sub_dt = datetime.fromisoformat(r["submission_date"]).replace(tzinfo=UTC)
        from datetime import timedelta

        due_dt = sub_dt + timedelta(hours=float(r["sla_days"]) * 24.0)
        res = predict_sla_deadline_risk(
            sub_dt,
            due_dt,
            sub_dt,  # strictly as-of intake (no future leakage)
            canonical_status="SUBMITTED",
            historical_stats=stats,
        )
        # Map categorical risk level to binary alert (AT_RISK / APPROACHING / OVERDUE)
        flagged = 1 if res.risk_level in {"AT_RISK", "APPROACHING", "OVERDUE"} else 0
        ratio = res.estimated_breach_ratio if res.estimated_breach_ratio is not None else 0.5
        preds.append((flagged, min(0.99, max(0.01, float(ratio) / 2.0))))

    y_pred = np.array([p[0] for p in preds], dtype=int)
    scores = np.array([p[1] for p in preds], dtype=float)
    tn, fp, fn, tp = confusion_matrix(y_true, y_pred, labels=[0, 1]).ravel()
    return {
        "name": "deterministic_sla_risk_v1_at_intake",
        "is_ml_model": False,
        "sample_size": int(len(y_true)),
        "roc_auc": round(float(roc_auc_score(y_true, scores)), 4),
        "pr_auc": round(float(average_precision_score(y_true, scores)), 4),
        "precision": round(float(precision_score(y_true, y_pred, zero_division=0)), 4),
        "recall": round(float(recall_score(y_true, y_pred, zero_division=0)), 4),
        "f1": round(float(f1_score(y_true, y_pred, zero_division=0)), 4),
        "accuracy_secondary": round(float(accuracy_score(y_true, y_pred)), 4),
        "confusion_matrix": {"tn": int(tn), "fp": int(fp), "fn": int(fn), "tp": int(tp)},
        "note": (
            "Evaluated using train-only historical durations at intake (case_age=0h). "
            "In live operation this rule engine incorporates elapsed case age and active SLA clock."
        ),
    }


def make_pipeline(*, include_text: bool, c_value: float = 0.5) -> Pipeline:
    cat_indices = list(range(len(CATEGORICAL_FEATURES)))
    num_idx = [len(CATEGORICAL_FEATURES)]
    text_idx = len(CATEGORICAL_FEATURES) + 1

    transformers: list[tuple[str, Any, Any]] = [
        (
            "cat",
            OneHotEncoder(handle_unknown="ignore", sparse_output=True),
            cat_indices,
        ),
        (
            "num",
            StandardScaler(with_mean=False),
            num_idx,
        ),
    ]
    if include_text:
        transformers.append(
            (
                "text",
                TfidfVectorizer(
                    ngram_range=(1, 2),
                    min_df=2,
                    max_features=300,
                    sublinear_tf=True,
                ),
                text_idx,
            )
        )

    pre = ColumnTransformer(transformers=transformers, remainder="drop")
    clf = LogisticRegression(
        alpha=1.0 / c_value,
        max_iter=1000,
        class_weight="balanced",
        random_state=42,
    )
    return Pipeline([("preprocess", pre), ("clf", clf)])


def _subgroup_coverage(
    rows: list[dict[str, Any]],
    y_true: np.ndarray,
    y_prob: np.ndarray,
    threshold: float,
    key: str,
) -> dict[str, Any]:
    buckets: dict[str, list[int]] = defaultdict(list)
    for i, r in enumerate(rows):
        buckets[r[key]].append(i)
    summary: dict[str, Any] = {}
    for k, idxs in sorted(buckets.items()):
        yt = y_true[idxs]
        yp = (y_prob[idxs] >= threshold).astype(int)
        summary[k] = {
            "count": len(idxs),
            "observed_breach_rate": round(float(np.mean(yt)), 4),
            "alert_rate": round(float(np.mean(yp)), 4),
            "sufficient_sample": len(idxs) >= 5,
        }
    return summary


def main() -> int:
    rows, data_audit = load_and_validate_sources()
    train, val, test, split_summary = split_chronological_grouped(rows)

    X_train_f = build_feature_rows(train)
    X_val_f = build_feature_rows(val)
    X_test_f = build_feature_rows(test)

    X_train = make_tabular_array(X_train_f)
    X_val = make_tabular_array(X_val_f)
    X_test = make_tabular_array(X_test_f)
    y_train = np.array([r["sla_breach_demo"] for r in train], dtype=int)
    y_val = np.array([r["sla_breach_demo"] for r in val], dtype=int)
    y_test = np.array([r["sla_breach_demo"] for r in test], dtype=int)

    # Baseline 1: majority class
    dummy = DummyClassifier(strategy="most_frequent")
    dummy.fit(X_train[:, : len(CATEGORICAL_FEATURES)], y_train)
    p_dummy_test = dummy.predict_proba(X_test[:, : len(CATEGORICAL_FEATURES)])[:, 1]
    dummy_metrics = compute_metrics(y_test, p_dummy_test, threshold=0.5)

    # Baseline 2: shrunk category/department breach rate
    shrunk_model = fit_shrunk_rate_baseline(train, shrinkage_m=5.0)
    p_shrunk_val = predict_shrunk_rate_baseline(shrunk_model, val)
    p_shrunk_test = predict_shrunk_rate_baseline(shrunk_model, test)
    shrunk_thr = select_threshold_on_validation(y_val, p_shrunk_val)
    shrunk_metrics = compute_metrics(y_test, p_shrunk_test, threshold=shrunk_thr)

    # Baseline 3: deterministic SLA risk engine
    det_metrics = evaluate_deterministic_sla_baseline(train, test)

    # Candidate ML models (selected purely on validation PR-AUC then Brier score)
    candidates: list[tuple[str, bool, float]] = [
        ("logreg_tabular_c0.25", False, 0.25),
        ("logreg_tabular_c1.0", False, 1.0),
        ("logreg_tabular_tfidf_c0.25", True, 0.25),
        ("logreg_tabular_tfidf_c0.5", True, 0.5),
    ]
    val_results: dict[str, Any] = {}
    best_name = ""
    best_pipe: Pipeline | None = None
    best_val_key = (-1.0, -1.0)
    best_include_text = False
    best_val_probs = np.array([])

    for name, inc_text, c_val in candidates:
        pipe = make_pipeline(include_text=inc_text, c_value=c_val)
        pipe.fit(X_train, y_train)
        p_val = pipe.predict_proba(X_val)[:, 1]
        thr = select_threshold_on_validation(y_val, p_val)
        m_val = compute_metrics(y_val, p_val, threshold=thr)
        val_results[name] = {
            "include_text": inc_text,
            "C": c_val,
            "validation_metrics": m_val,
        }
        rank_key = (m_val["pr_auc"] or 0.0, -m_val["brier_score"])
        if rank_key > best_val_key:
            best_val_key = rank_key
            best_name = name
            best_pipe = pipe
            best_include_text = inc_text
            best_val_probs = p_val

    assert best_pipe is not None
    raw_thr = select_threshold_on_validation(y_val, best_val_probs)
    raw_val_brier = float(brier_score_loss(y_val, best_val_probs))
    p_test_raw = best_pipe.predict_proba(X_test)[:, 1]

    # Simple Platt/sigmoid calibration fit strictly on validation slice; only keep if Brier drops.
    eps = 1e-6
    val_clipped = np.clip(best_val_probs, eps, 1.0 - eps)
    val_logits = np.log(val_clipped / (1.0 - val_clipped)).reshape(-1, 1)
    calibrator = LogisticRegression(alpha=1.0, max_iter=500, random_state=42)
    calibrator.fit(val_logits, y_val)
    val_cal = calibrator.predict_proba(val_logits)[:, 1]
    cal_val_brier = float(brier_score_loss(y_val, val_cal))

    use_calibration = cal_val_brier + 1e-4 < raw_val_brier
    if use_calibration:
        test_clipped = np.clip(p_test_raw, eps, 1.0 - eps)
        test_logits = np.log(test_clipped / (1.0 - test_clipped)).reshape(-1, 1)
        p_test_final = calibrator.predict_proba(test_logits)[:, 1]
        active_thr = select_threshold_on_validation(y_val, val_cal)
        calibration_note = (
            f"Sigmoid calibration fit on validation slice improved Brier score "
            f"from {raw_val_brier:.4f} to {cal_val_brier:.4f}."
        )
    else:
        calibrator = None
        p_test_final = p_test_raw
        active_thr = raw_thr
        calibration_note = (
            f"Uncalibrated probabilities retained (validation sigmoid Brier {cal_val_brier:.4f} "
            f"did not meaningfully improve raw Brier {raw_val_brier:.4f})."
        )

    final_test_metrics = compute_metrics(y_test, p_test_final, threshold=active_thr)
    raw_test_metrics = compute_metrics(y_test, p_test_raw, threshold=raw_thr)

    # Honest release gate check: does ML meaningfully beat shrunk historical baseline on test?
    beats_majority_brier = final_test_metrics["brier_score"] < dummy_metrics["brier_score"]
    beats_shrunk_pr_auc = (final_test_metrics["pr_auc"] or 0.0) > (shrunk_metrics["pr_auc"] or 0.0)
    demo_enabled = True  # Explicitly marked SYNTHETIC_DEMO / NOT FOR OPERATIONAL DECISIONS

    # Save reproducible artifacts outside git
    ARTIFACT_DIR.mkdir(parents=True, exist_ok=True)
    SPLITS_DIR.mkdir(parents=True, exist_ok=True)

    artifact_bundle = {
        "pipeline": best_pipe,
        "calibrator": calibrator,
        "categorical_features": CATEGORICAL_FEATURES,
        "numeric_features": NUMERIC_FEATURES,
        "text_feature": TEXT_FEATURE,
        "include_text": best_include_text,
        "feature_schema_version": FEATURE_SCHEMA_VERSION,
        "model_version": MODEL_VERSION,
        "label_version": LABEL_VERSION,
        "source_kind": SOURCE_KIND,
    }
    model_path = ARTIFACT_DIR / "model.joblib"
    joblib.dump(artifact_bundle, model_path)
    model_sha256 = sha256_file(model_path)

    split_manifest_path = SPLITS_DIR / "sla_breach_demo_v1_splits.json"
    split_manifest_path.write_text(
        json.dumps(
            {
                "split_summary": split_summary,
                "train_ids": [r["grievance_id"] for r in train],
                "validation_ids": [r["grievance_id"] for r in val],
                "test_ids": [r["grievance_id"] for r in test],
            },
            indent=2,
        ),
        encoding="utf-8",
    )

    trained_at = datetime.now(UTC).isoformat()
    evaluation_report = {
        "model_name": MODEL_NAME,
        "model_version": MODEL_VERSION,
        "selected_candidate": best_name,
        "source_kind": SOURCE_KIND,
        "label_version": LABEL_VERSION,
        "feature_schema_version": FEATURE_SCHEMA_VERSION,
        "trained_at": trained_at,
        "train_cutoff_date": split_summary["train"]["max_date"],
        "data_audit": data_audit,
        "split_summary": split_summary,
        "validation_candidates": val_results,
        "baselines_test": {
            "majority_class": dummy_metrics,
            "shrunk_historical_rate": shrunk_metrics,
            "deterministic_sla_risk_v1": det_metrics,
        },
        "ml_test_raw": raw_test_metrics,
        "ml_test_final": final_test_metrics,
        "is_calibrated": use_calibration,
        "calibration_note": calibration_note,
        "subgroup_coverage_test": {
            "by_department": _subgroup_coverage(
                test, y_test, p_test_final, active_thr, "department_id"
            ),
            "by_taluka": _subgroup_coverage(
                test, y_test, p_test_final, active_thr, "broad_location_taluka"
            ),
        },
        "release_gate_assessment": {
            "demo_mode_enabled": demo_enabled,
            "production_mode_enabled": False,
            "beats_majority_brier": beats_majority_brier,
            "beats_shrunk_pr_auc": beats_shrunk_pr_auc,
            "production_blocker": (
                "Trained solely on synthetic demonstration data (496 completed rows, "
                "35 total Nanded-taluka rows, calendar-day SLA approximation). "
                "Production activation requires approved operational labels, "
                "official working-day sla_due_at/resolved_at outcomes, and owner sign-off."
            ),
        },
    }

    eval_path = ARTIFACT_DIR / "evaluation_report.json"
    eval_path.write_text(json.dumps(evaluation_report, indent=2), encoding="utf-8")

    manifest = {
        "model_name": MODEL_NAME,
        "model_version": MODEL_VERSION,
        "selected_candidate": best_name,
        "source_kind": SOURCE_KIND,
        "label_version": LABEL_VERSION,
        "feature_schema_version": FEATURE_SCHEMA_VERSION,
        "allowed_features": CATEGORICAL_FEATURES + NUMERIC_FEATURES + [TEXT_FEATURE],
        "forbidden_leakage_fields": sorted(FORBIDDEN_LEAKAGE_FIELDS),
        "include_text": best_include_text,
        "is_calibrated": use_calibration,
        "calibration_note": calibration_note,
        "thresholds": {
            "high_risk": active_thr,
            "medium_risk": round(max(0.30, active_thr - 0.15), 3),
        },
        "dataset_sha256": data_audit["source_hashes"]["mock_grievance_history.csv"],
        "source_hashes": data_audit["source_hashes"],
        "train_cutoff_date": split_summary["train"]["max_date"],
        "sample_size_train": len(train),
        "sample_size_validation": len(val),
        "sample_size_test": len(test),
        "sample_size_completed_total": len(rows),
        "sample_size_open_excluded": data_audit["row_counts"]["excluded_open_unlabeled"],
        "trained_at": trained_at,
        "artifact_file": "model.joblib",
        "artifact_sha256": model_sha256,
        "package_versions": {
            "python": platform.python_version(),
            "scikit_learn": sklearn.__version__,
            "scipy": scipy.__version__,
            "numpy": np.__version__,
            "joblib": joblib.__version__,
        },
        "metrics_summary": {
            "pr_auc": final_test_metrics["pr_auc"],
            "roc_auc": final_test_metrics["roc_auc"],
            "brier_score": final_test_metrics["brier_score"],
            "precision": final_test_metrics["precision"],
            "recall": final_test_metrics["recall"],
            "f1": final_test_metrics["f1"],
            "accuracy_secondary": final_test_metrics["accuracy_secondary"],
            "threshold": final_test_metrics["threshold"],
        },
        "baselines_summary": {
            "majority_brier": dummy_metrics["brier_score"],
            "majority_pr_auc": dummy_metrics["pr_auc"],
            "shrunk_brier": shrunk_metrics["brier_score"],
            "shrunk_pr_auc": shrunk_metrics["pr_auc"],
            "shrunk_roc_auc": shrunk_metrics["roc_auc"],
            "deterministic_sla_f1": det_metrics["f1"],
        },
        "enabled_in_demo": demo_enabled,
        "enabled_for_production": False,
        "limitations": [
            "SYNTHETIC_DEMO ONLY — NOT FOR OPERATIONAL DECISIONS.",
            "Label is calendar-day approximation (resolution_date - submission_date).days > sla_days.",
            "304 unresolved records are excluded from supervised labels.",
            "Only 35 of 800 source rows are in Nanded taluka; no ward-level accuracy claimed.",
            "Sensitive and identity_hiding flags are enforced deterministically outside the model.",
        ],
    }
    manifest_path = ARTIFACT_DIR / "manifest.json"
    manifest_path.write_text(json.dumps(manifest, indent=2), encoding="utf-8")

    print(json.dumps(manifest, indent=2))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
