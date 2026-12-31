"""Unified reproducible ML training & benchmark suite over ALL valid datasets in `data/source/`.

Datasets used (zero edits to `data/source/`):
  1. `mock_grievance_history.csv` (800 rows: 496 completed with real `resolution_date` outcomes,
     304 open/unresolved excluded from supervised SLA & duration labels).
  2. `grievance_category_master.csv` (V1, 30 categories) + `department_directory.csv` (V1, 20 depts).
  3. `HackFusion_Policy_Updates/V2, V3, V4/`:
     - `policy_cases.csv` (8,000 × 3 = 24,000 rows, state in {'NEW', 'OPEN'}).
       IMPORTANT: These have NO `resolution_date` / SLA outcome labels, so they are NOT used to
       fabricate SLA-breach labels. They ARE used legitimately for `category_department_classifier`
       (24,800 real labeled rows covering all 60 categories C001-C060 and all 28 departments D001-D028).
     - `grievance_category_master.csv` (40 / 50 / 60 categories)
     - `department_directory.csv` (28 departments)
     - `local_rules.csv` (160 / 200 / 240 taluka override rules)
  4. `HackFusion_Policy_Updates/invalid_V3/` is strictly EXCLUDED (negative rollback test fixtures).

Models trained, calibrated, benchmarked, and saved outside git under `data/processed/ml_artifacts/`:
  1. `sla_breach_classifier` (`sla_breach_demo_v2`) — 496 completed rows (binary SLA breach).
  2. `category_department_classifier` (`category_dept_demo_v1`) — ALL 24,800 rows (60 categories).
  3. `resolution_duration_regressor` (`resolution_days_demo_v1`) — 496 completed rows (days).

All models are tagged `source_kind: "SYNTHETIC_DEMO"` and `enabled_for_production: false`.

Usage (from repo root):
  backend/.venv/Scripts/python.exe backend/scripts/ml/train_all_models.py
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
from sklearn.dummy import DummyClassifier, DummyRegressor  # noqa: E402
from sklearn.ensemble import (  # noqa: E402
    GradientBoostingClassifier,
    GradientBoostingRegressor,
    RandomForestClassifier,
)
from sklearn.feature_extraction.text import TfidfVectorizer  # noqa: E402
from sklearn.linear_model import LogisticRegression, Ridge  # noqa: E402
from sklearn.metrics import (  # noqa: E402
    accuracy_score,
    average_precision_score,
    brier_score_loss,
    confusion_matrix,
    f1_score,
    mean_absolute_error,
    precision_score,
    r2_score,
    recall_score,
    roc_auc_score,
    root_mean_squared_error,
)
from sklearn.model_selection import GroupShuffleSplit  # noqa: E402
from sklearn.naive_bayes import ComplementNB  # noqa: E402
from sklearn.pipeline import Pipeline  # noqa: E402
from sklearn.preprocessing import OneHotEncoder, StandardScaler  # noqa: E402

SOURCE_DIR = REPO_ROOT / "data" / "source"
HISTORY_CSV = SOURCE_DIR / "mock_grievance_history.csv"
V1_CAT_CSV = SOURCE_DIR / "grievance_category_master.csv"
V1_DEPT_CSV = SOURCE_DIR / "department_directory.csv"
POLICY_DIR = SOURCE_DIR / "HackFusion_Policy_Updates"

ARTIFACTS_ROOT = REPO_ROOT / "data" / "processed" / "ml_artifacts"
SPLITS_DIR = REPO_ROOT / "data" / "processed" / "ml_splits"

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
ALL_SLA_COLS = CATEGORICAL_FEATURES + NUMERIC_FEATURES


def sha256_file(path: Path) -> str:
    return hashlib.sha256(path.read_bytes()).hexdigest()


def _normalize_text(text: str) -> str:
    return " ".join((text or "").strip().lower().split())


def _parse_date(raw: str | None) -> date | None:
    s = (raw or "").strip()
    return date.fromisoformat(s[:10]) if s else None


def _season_for_month(month: int) -> str:
    if month in {6, 7, 8, 9}:
        return "monsoon"
    if month in {10, 11, 12, 1, 2}:
        return "post_monsoon_winter"
    return "summer"


def _load_csv(path: Path) -> list[dict[str, str]]:
    with path.open("r", encoding="utf-8-sig", newline="") as fh:
        return list(csv.DictReader(fh))


def _collect_source_audit() -> tuple[
    list[dict[str, Any]],
    list[dict[str, Any]],
    dict[str, str],
    dict[str, Any],
]:
    """Load all valid CSVs in `data/source/` (excluding `invalid_V3/` negative test fixtures)."""
    history = _load_csv(HISTORY_CSV)
    v1_cats = _load_csv(V1_CAT_CSV)
    v1_depts = _load_csv(V1_DEPT_CSV)

    # Latest authoritative category -> department mapping (V4 covers all 60 categories / 28 depts)
    cat_to_dept: dict[str, str] = {}
    cat_meta: dict[str, dict[str, str]] = {}
    policy_hashes: dict[str, str] = {
        "mock_grievance_history.csv": sha256_file(HISTORY_CSV),
        "grievance_category_master.csv": sha256_file(V1_CAT_CSV),
        "department_directory.csv": sha256_file(V1_DEPT_CSV),
    }

    for r in v1_cats:
        cid = r["category_id"].strip()
        cat_to_dept[cid] = r["responsible_department_id"].strip()
        cat_meta[cid] = r

    policy_rows: list[dict[str, Any]] = []
    version_counts: dict[str, int] = {"V1_history": len(history)}
    local_rules_counts: dict[str, int] = {}

    for ver in ("V2", "V3", "V4"):
        vdir = POLICY_DIR / ver
        vcats_path = vdir / "grievance_category_master.csv"
        vdepts_path = vdir / "department_directory.csv"
        vrules_path = vdir / "local_rules.csv"
        vcases_path = vdir / "policy_cases.csv"
        for p in (vcats_path, vdepts_path, vrules_path, vcases_path):
            policy_hashes[f"HackFusion_Policy_Updates/{ver}/{p.name}"] = sha256_file(p)

        vcats = _load_csv(vcats_path)
        for r in vcats:
            cid = r["category_id"].strip()
            cat_to_dept[cid] = r["responsible_department_id"].strip()
            cat_meta[cid] = r

        vrules = _load_csv(vrules_path)
        local_rules_counts[ver] = len(vrules)
        rule_dept_override: dict[tuple[str, str], str] = {}
        for r in vrules:
            rule_dept_override[(r["category_id"].strip(), r["taluka"].strip().lower())] = r[
                "department_id"
            ].strip()

        vcases = _load_csv(vcases_path)
        version_counts[f"{ver}_policy_cases"] = len(vcases)
        for r in vcases:
            cid = r["category_id"].strip()
            tal = r["taluka"].strip()
            dept = rule_dept_override.get((cid, tal.lower()), cat_to_dept.get(cid, "UNKNOWN"))
            policy_rows.append(
                {
                    "id": r["test_id"].strip(),
                    "version": ver,
                    "category_id": cid,
                    "department_id": dept,
                    "taluka": tal,
                    "locality": r["locality"].strip(),
                    "complaint_text": r["complaint_text"].strip(),
                    "text_group": hashlib.sha256(
                        _normalize_text(r["complaint_text"]).encode("utf-8")
                    ).hexdigest()[:16],
                }
            )

    # Build completed V1 rows (ONLY rows with real `resolution_date` outcome labels!)
    completed_sla_rows: list[dict[str, Any]] = []
    excluded_open = 0
    for r in history:
        cid = r["category_id"].strip()
        dept = r["department_id"].strip()
        tal = r["broad_location_taluka"].strip()
        loc = r["broad_location_locality"].strip()
        text = r["complaint_text"].strip()
        policy_rows.append(
            {
                "id": r["grievance_id"].strip(),
                "version": "V1",
                "category_id": cid,
                "department_id": dept,
                "taluka": tal,
                "locality": loc,
                "complaint_text": text,
                "text_group": hashlib.sha256(
                    _normalize_text(text).encode("utf-8")
                ).hexdigest()[:16],
            }
        )
        if (r.get("status") or "").strip() not in {"Resolved", "Closed"}:
            excluded_open += 1
            continue
        sub_dt = _parse_date(r.get("submission_date"))
        res_dt = _parse_date(r.get("resolution_date"))
        if sub_dt is None or res_dt is None or res_dt < sub_dt:
            continue
        sla_days = float(r["sla_days"])
        dur_days = float((res_dt - sub_dt).days)
        completed_sla_rows.append(
            {
                "grievance_id": r["grievance_id"].strip(),
                "submission_date": sub_dt.isoformat(),
                "duration_days": dur_days,
                "sla_breach_demo": 1 if dur_days > sla_days else 0,
                "category_id": cid,
                "subcategory": r["subcategory"].strip(),
                "department_id": dept,
                "broad_location_taluka": tal,
                "broad_location_locality": loc,
                "priority": r["priority"].strip().upper(),
                "sla_days": sla_days,
                "submission_weekday": str(sub_dt.weekday()),
                "submission_month": str(sub_dt.month),
                "submission_season": _season_for_month(sub_dt.month),
                "text_group": hashlib.sha256(
                    _normalize_text(text).encode("utf-8")
                ).hexdigest()[:16],
            }
        )

    audit = {
        "source_hashes": policy_hashes,
        "dataset_row_counts": version_counts,
        "local_rules_counts": local_rules_counts,
        "total_labeled_category_rows": len(policy_rows),
        "unique_categories_covered": len({r["category_id"] for r in policy_rows}),
        "unique_departments_covered": len({r["department_id"] for r in policy_rows}),
        "unique_texts_total": len({r["text_group"] for r in policy_rows}),
        "sla_completed_rows": len(completed_sla_rows),
        "sla_excluded_open_v1": excluded_open,
        "sla_excluded_policy_cases_no_resolution_date": 24000,
        "invalid_v3_excluded": True,
        "v1_departments": len(v1_depts),
        "v4_categories": len(cat_meta),
    }
    return completed_sla_rows, policy_rows, cat_to_dept, audit


def _split_sla_grouped(
    rows: list[dict[str, Any]],
) -> tuple[list[dict[str, Any]], list[dict[str, Any]], list[dict[str, Any]], dict[str, Any]]:
    groups: dict[str, list[dict[str, Any]]] = defaultdict(list)
    for row in rows:
        groups[row["text_group"]].append(row)
    ordered = sorted(
        groups.items(),
        key=lambda kv: (min(r["submission_date"] for r in kv[1]), max(r["grievance_id"] for r in kv[1])),
    )
    total = len(rows)
    train_cut = int(total * 0.60)
    val_cut = int(total * 0.80)
    train: list[dict[str, Any]] = []
    val: list[dict[str, Any]] = []
    test: list[dict[str, Any]] = []
    cursor = 0
    for _gk, grp in ordered:
        grp_s = sorted(grp, key=lambda r: (r["submission_date"], r["grievance_id"]))
        if cursor < train_cut:
            train.extend(grp_s)
        elif cursor < val_cut:
            val.extend(grp_s)
        else:
            test.extend(grp_s)
        cursor += len(grp_s)

    overlap = (
        len({r["text_group"] for r in train} & {r["text_group"] for r in val})
        + len({r["text_group"] for r in train} & {r["text_group"] for r in test})
        + len({r["text_group"] for r in val} & {r["text_group"] for r in test})
    )
    assert overlap == 0, f"Leakage detected: {overlap}"
    summary = {
        "strategy": "chronological_by_group_earliest_submission_date",
        "group_overlap_count": overlap,
        "train": len(train),
        "validation": len(val),
        "test": len(test),
    }
    return train, val, test, summary


def _to_sla_array(rows: list[dict[str, Any]]) -> np.ndarray:
    return np.array([[r[c] for c in ALL_SLA_COLS] for r in rows], dtype=object)


def _cls_metrics(y_true: np.ndarray, y_prob: np.ndarray, thr: float) -> dict[str, Any]:
    y_pred = (y_prob >= thr).astype(int)
    tn, fp, fn, tp = confusion_matrix(y_true, y_pred, labels=[0, 1]).ravel()
    return {
        "threshold": round(thr, 3),
        "pr_auc": round(float(average_precision_score(y_true, y_prob)), 4),
        "roc_auc": round(float(roc_auc_score(y_true, y_prob)), 4),
        "brier_score": round(float(brier_score_loss(y_true, y_prob)), 4),
        "precision": round(float(precision_score(y_true, y_pred, zero_division=0)), 4),
        "recall": round(float(recall_score(y_true, y_pred, zero_division=0)), 4),
        "f1": round(float(f1_score(y_true, y_pred, zero_division=0)), 4),
        "accuracy_secondary": round(float(accuracy_score(y_true, y_pred)), 4),
        "confusion_matrix": {"tn": int(tn), "fp": int(fp), "fn": int(fn), "tp": int(tp)},
    }


def _select_thr(y_val: np.ndarray, p_val: np.ndarray) -> float:
    best_thr, best_sc = 0.50, -1.0
    for thr in np.linspace(0.35, 0.80, 19):
        yp = (p_val >= thr).astype(int)
        f1 = float(f1_score(y_val, yp, zero_division=0))
        rec = float(recall_score(y_val, yp, zero_division=0))
        ar = float(np.mean(yp))
        sc = 0.65 * f1 + 0.35 * rec - (0.08 if ar > 0.90 else 0.0)
        if sc > best_sc:
            best_sc, best_thr = sc, float(thr)
    return round(best_thr, 3)


def _train_sla_breach_suite(
    train: list[dict[str, Any]],
    val: list[dict[str, Any]],
    test: list[dict[str, Any]],
    split_summary: dict[str, Any],
    audit: dict[str, Any],
    trained_at: str,
) -> dict[str, Any]:
    X_tr, X_va, X_te = _to_sla_array(train), _to_sla_array(val), _to_sla_array(test)
    y_tr = np.array([r["sla_breach_demo"] for r in train], dtype=int)
    y_va = np.array([r["sla_breach_demo"] for r in val], dtype=int)
    y_te = np.array([r["sla_breach_demo"] for r in test], dtype=int)

    def _pre(dense: bool = False) -> ColumnTransformer:
        return ColumnTransformer(
            [
                ("cat", OneHotEncoder(handle_unknown="ignore", sparse_output=not dense), list(range(len(CATEGORICAL_FEATURES)))),
                ("num", StandardScaler(with_mean=not dense), [len(CATEGORICAL_FEATURES)]),
            ],
            remainder="drop",
        )

    # Baselines
    dummy = DummyClassifier(strategy="most_frequent").fit(X_tr, y_tr)
    dummy_m = _cls_metrics(y_te, dummy.predict_proba(X_te)[:, 1], 0.5)

    g_rate = float(np.mean(y_tr))
    m_shrink = 5.0
    cat_b: dict[str, list[int]] = defaultdict(list)
    dept_b: dict[str, list[int]] = defaultdict(list)
    for r in train:
        cat_b[r["category_id"]].append(r["sla_breach_demo"])
        dept_b[r["department_id"]].append(r["sla_breach_demo"])
    cat_r = {k: (sum(v) + m_shrink * g_rate) / (len(v) + m_shrink) for k, v in cat_b.items()}
    dept_r = {k: (sum(v) + m_shrink * g_rate) / (len(v) + m_shrink) for k, v in dept_b.items()}

    def _shrunk(rs: list[dict[str, Any]]) -> np.ndarray:
        return np.array(
            [cat_r.get(r["category_id"], dept_r.get(r["department_id"], g_rate)) for r in rs],
            dtype=float,
        )

    p_sh_va, p_sh_te = _shrunk(val), _shrunk(test)
    shrunk_thr = _select_thr(y_va, p_sh_va)
    shrunk_m = _cls_metrics(y_te, p_sh_te, shrunk_thr)

    candidates: dict[str, Pipeline] = {
        "logreg_alpha1.0": Pipeline(
            # pyrefly: ignore[unexpected-keyword]
            [("preprocess", _pre()), ("clf", LogisticRegression(alpha=1.0, max_iter=1000, class_weight="balanced", random_state=42))]
        ),
        "logreg_alpha4.0": Pipeline(
            # pyrefly: ignore[unexpected-keyword]
            [("preprocess", _pre()), ("clf", LogisticRegression(alpha=4.0, max_iter=1000, class_weight="balanced", random_state=42))]
        ),
        "random_forest": Pipeline(
            [
                ("preprocess", _pre(dense=True)),
                ("clf", RandomForestClassifier(n_estimators=250, max_depth=6, min_samples_leaf=5, class_weight="balanced", random_state=42, n_jobs=-1)),
            ]
        ),
        "gradient_boosting": Pipeline(
            [
                ("preprocess", _pre(dense=True)),
                ("clf", GradientBoostingClassifier(n_estimators=100, max_depth=3, learning_rate=0.05, subsample=0.8, random_state=42)),
            ]
        ),
    }

    bench_val: dict[str, Any] = {}
    bench_test: dict[str, Any] = {
        "majority_class": dummy_m,
        "shrunk_historical_rate": shrunk_m,
    }
    best_name, best_pipe, best_key, best_pva = "", None, (-1.0, -1.0), np.array([])

    for cname, pipe in candidates.items():
        pipe.fit(X_tr, y_tr)
        pva = pipe.predict_proba(X_va)[:, 1]
        pte = pipe.predict_proba(X_te)[:, 1]
        thr = _select_thr(y_va, pva)
        mv = _cls_metrics(y_va, pva, thr)
        mt = _cls_metrics(y_te, pte, thr)
        bench_val[cname] = mv
        bench_test[cname] = mt
        key = (mv["pr_auc"], -mv["brier_score"])
        if key > best_key:
            best_key, best_name, best_pipe, best_pva = key, cname, pipe, pva

    assert best_pipe is not None
    # Sigmoid calibration strictly on validation slice; keep only if Brier strictly improves.
    eps = 1e-6
    va_logits = np.log(np.clip(best_pva, eps, 1 - eps) / (1 - np.clip(best_pva, eps, 1 - eps))).reshape(-1, 1)
    raw_va_brier = float(brier_score_loss(y_va, best_pva))
    # pyrefly: ignore[unexpected-keyword]
    cal = LogisticRegression(alpha=1.0, max_iter=500, random_state=42).fit(va_logits, y_va)
    cal_va = cal.predict_proba(va_logits)[:, 1]
    cal_va_brier = float(brier_score_loss(y_va, cal_va))

    pte_raw = best_pipe.predict_proba(X_te)[:, 1]
    if cal_va_brier + 1e-4 < raw_va_brier:
        te_logits = np.log(np.clip(pte_raw, eps, 1 - eps) / (1 - np.clip(pte_raw, eps, 1 - eps))).reshape(-1, 1)
        pte_final = cal.predict_proba(te_logits)[:, 1]
        active_thr = _select_thr(y_va, cal_va)
        is_cal = True
        calibrator = cal
        cal_note = f"Sigmoid calibration improved val Brier {raw_va_brier:.4f} -> {cal_va_brier:.4f}."
    else:
        pte_final = pte_raw
        active_thr = _select_thr(y_va, best_pva)
        is_cal = False
        calibrator = None
        cal_note = f"Uncalibrated retained (val Brier {raw_va_brier:.4f} vs cal {cal_va_brier:.4f})."

    final_m = _cls_metrics(y_te, pte_final, active_thr)

    out_dir = ARTIFACTS_ROOT / "sla_breach_demo_v2"
    out_dir.mkdir(parents=True, exist_ok=True)
    bundle = {
        "pipeline": best_pipe,
        "calibrator": calibrator,
        "categorical_features": CATEGORICAL_FEATURES,
        "numeric_features": NUMERIC_FEATURES,
        "text_feature": "complaint_text",
        "include_text": False,
        "feature_schema_version": "2",
        "model_version": "sla-breach-suite-demo-v2",
        "label_version": "calendar_days_approx_v1",
        "source_kind": SOURCE_KIND,
    }
    model_path = out_dir / "model.joblib"
    joblib.dump(bundle, model_path)
    art_sha = sha256_file(model_path)

    manifest = {
        "model_name": "sla_breach_classifier",
        "model_version": "sla-breach-suite-demo-v2",
        "selected_candidate": best_name,
        "source_kind": SOURCE_KIND,
        "label_version": "calendar_days_approx_v1",
        "feature_schema_version": "2",
        "allowed_features": ALL_SLA_COLS,
        "is_calibrated": is_cal,
        "calibration_note": cal_note,
        "thresholds": {"high_risk": active_thr, "medium_risk": round(max(0.30, active_thr - 0.15), 3)},
        "dataset_sha256": audit["source_hashes"]["mock_grievance_history.csv"],
        "sample_size_train": len(train),
        "sample_size_validation": len(val),
        "sample_size_test": len(test),
        "sample_size_completed_total": len(train) + len(val) + len(test),
        "sample_size_open_excluded": audit["sla_excluded_open_v1"],
        "policy_cases_excluded_no_outcome": 24000,
        "trained_at": trained_at,
        "artifact_file": "model.joblib",
        "artifact_sha256": art_sha,
        "metrics_summary": final_m,
        "baselines_summary": {
            "majority_brier": dummy_m["brier_score"],
            "majority_pr_auc": dummy_m["pr_auc"],
            "shrunk_brier": shrunk_m["brier_score"],
            "shrunk_pr_auc": shrunk_m["pr_auc"],
            "shrunk_roc_auc": shrunk_m["roc_auc"],
        },
        "validation_benchmarks": bench_val,
        "test_benchmarks": bench_test,
        "enabled_in_demo": True,
        "enabled_for_production": False,
        "limitations": [
            "SYNTHETIC_DEMO ONLY — NOT FOR OPERATIONAL DECISIONS.",
            "Trained strictly on 496 completed V1 rows with real resolution_date outcomes.",
            "24,000 V2/V3/V4 policy_cases rows have only state NEW/OPEN (no resolution_date), so they are NOT used to fabricate SLA-breach labels.",
        ],
    }
    (out_dir / "manifest.json").write_text(json.dumps(manifest, indent=2), encoding="utf-8")
    (out_dir / "evaluation_report.json").write_text(
        json.dumps({"split_summary": split_summary, "manifest": manifest}, indent=2), encoding="utf-8"
    )
    return manifest


def _train_category_department_classifier(
    policy_rows: list[dict[str, Any]],
    cat_to_dept: dict[str, str],
    audit: dict[str, Any],
    trained_at: str,
) -> dict[str, Any]:
    """Train 60-category / 28-department classifier on ALL 24,800 rows (grouped by text!)."""
    texts = [r["complaint_text"] for r in policy_rows]
    labels = np.array([r["category_id"] for r in policy_rows])
    groups = np.array([r["text_group"] for r in policy_rows])

    gss1 = GroupShuffleSplit(n_splits=1, test_size=0.20, random_state=42)
    train_val_idx, test_idx = next(gss1.split(texts, labels, groups))
    tv_groups = groups[train_val_idx]
    gss2 = GroupShuffleSplit(n_splits=1, test_size=0.25, random_state=42)
    tr_rel, va_rel = next(gss2.split([texts[i] for i in train_val_idx], labels[train_val_idx], tv_groups))
    train_idx = train_val_idx[tr_rel]
    val_idx = train_val_idx[va_rel]

    overlap = (
        len(set(groups[train_idx]) & set(groups[val_idx]))
        + len(set(groups[train_idx]) & set(groups[test_idx]))
        + len(set(groups[val_idx]) & set(groups[test_idx]))
    )
    assert overlap == 0, f"Text leakage detected: {overlap}"

    X_tr = [texts[i] for i in train_idx]
    y_tr = labels[train_idx]
    X_va = [texts[i] for i in val_idx]
    y_va = labels[val_idx]
    X_te = [texts[i] for i in test_idx]
    y_te = labels[test_idx]
    dept_te = np.array([policy_rows[i]["department_id"] for i in test_idx])

    candidates: dict[str, Pipeline] = {
        "tfidf_word_logreg": Pipeline(
            [
                ("tfidf", TfidfVectorizer(ngram_range=(1, 2), min_df=2, max_features=6000, sublinear_tf=True)),
                # pyrefly: ignore[unexpected-keyword]
                ("clf", LogisticRegression(alpha=0.25, max_iter=1000, random_state=42)),
            ]
        ),
        "tfidf_complement_nb": Pipeline(
            [
                ("tfidf", TfidfVectorizer(ngram_range=(1, 2), min_df=2, max_features=6000, sublinear_tf=True)),
                ("clf", ComplementNB(alpha=0.3)),
            ]
        ),
        "tfidf_char_word_logreg": Pipeline(
            [
                ("tfidf", TfidfVectorizer(analyzer="char_wb", ngram_range=(3, 5), min_df=3, max_features=12000, sublinear_tf=True)),
                # pyrefly: ignore[unexpected-keyword]
                ("clf", LogisticRegression(alpha=0.25, max_iter=1000, random_state=42)),
            ]
        ),
    }

    bench_val: dict[str, Any] = {}
    bench_test: dict[str, Any] = {}
    best_name, best_pipe, best_macro = "", None, -1.0

    for cname, pipe in candidates.items():
        pipe.fit(X_tr, y_tr)
        pv = pipe.predict(X_va)
        pt = pipe.predict(X_te)
        classes = list(pipe.named_steps["clf"].classes_)
        proba_te = pipe.predict_proba(X_te)
        top3_hits = 0
        for row_idx, probs in enumerate(proba_te):
            top3 = [classes[j] for j in np.argsort(probs)[-3:]]
            if y_te[row_idx] in top3:
                top3_hits += 1
        dept_pred = np.array([cat_to_dept.get(c, "UNKNOWN") for c in pt])

        mv = {
            "top1_accuracy": round(float(accuracy_score(y_va, pv)), 4),
            "macro_f1": round(float(f1_score(y_va, pv, average="macro", zero_division=0)), 4),
            "weighted_f1": round(float(f1_score(y_va, pv, average="weighted", zero_division=0)), 4),
        }
        mt = {
            "top1_accuracy": round(float(accuracy_score(y_te, pt)), 4),
            "top3_accuracy": round(float(top3_hits / len(y_te)), 4),
            "macro_f1": round(float(f1_score(y_te, pt, average="macro", zero_division=0)), 4),
            "weighted_f1": round(float(f1_score(y_te, pt, average="weighted", zero_division=0)), 4),
            "derived_department_accuracy": round(float(accuracy_score(dept_te, dept_pred)), 4),
        }
        bench_val[cname] = mv
        bench_test[cname] = mt
        if mv["macro_f1"] > best_macro:
            best_macro, best_name, best_pipe = mv["macro_f1"], cname, pipe

    assert best_pipe is not None
    out_dir = ARTIFACTS_ROOT / "category_dept_demo_v1"
    out_dir.mkdir(parents=True, exist_ok=True)
    model_path = out_dir / "model.joblib"
    joblib.dump(
        {
            "pipeline": best_pipe,
            "cat_to_dept": cat_to_dept,
            "model_version": "category-dept-tfidf-demo-v1",
            "source_kind": SOURCE_KIND,
        },
        model_path,
    )
    art_sha = sha256_file(model_path)

    manifest = {
        "model_name": "category_department_classifier",
        "model_version": "category-dept-tfidf-demo-v1",
        "selected_candidate": best_name,
        "source_kind": SOURCE_KIND,
        "label_version": "v1_v2_v3_v4_category_master",
        "feature_schema_version": "1",
        "allowed_features": ["complaint_text"],
        "is_calibrated": False,
        "dataset_row_counts": audit["dataset_row_counts"],
        "total_rows_used": len(policy_rows),
        "unique_categories": len(set(labels)),
        "unique_departments": len(set(cat_to_dept.values())),
        "group_overlap_count": overlap,
        "sample_size_train": int(len(train_idx)),
        "sample_size_validation": int(len(val_idx)),
        "sample_size_test": int(len(test_idx)),
        "trained_at": trained_at,
        "artifact_file": "model.joblib",
        "artifact_sha256": art_sha,
        "metrics_summary": bench_test[best_name],
        "validation_benchmarks": bench_val,
        "test_benchmarks": bench_test,
        "enabled_in_demo": True,
        "enabled_for_production": False,
        "limitations": [
            "SYNTHETIC_DEMO ONLY — trained on ALL 24,800 synthetic V1+V2+V3+V4 complaint texts (grouped split, zero text overlap).",
            "Advisory category suggestion only; deterministic Category Master + local_rules.csv always govern final routing, SLA, and sensitivity.",
        ],
    }
    (out_dir / "manifest.json").write_text(json.dumps(manifest, indent=2), encoding="utf-8")
    return manifest


def _train_resolution_duration_regressor(
    train: list[dict[str, Any]],
    val: list[dict[str, Any]],
    test: list[dict[str, Any]],
    trained_at: str,
) -> dict[str, Any]:
    """Train expected resolution-days regressor strictly on 496 completed V1 rows."""
    X_tr, X_va, X_te = _to_sla_array(train), _to_sla_array(val), _to_sla_array(test)
    y_tr = np.array([r["duration_days"] for r in train], dtype=float)
    y_va = np.array([r["duration_days"] for r in val], dtype=float)
    y_te = np.array([r["duration_days"] for r in test], dtype=float)

    def _pre(dense: bool = False) -> ColumnTransformer:
        return ColumnTransformer(
            [
                ("cat", OneHotEncoder(handle_unknown="ignore", sparse_output=not dense), list(range(len(CATEGORICAL_FEATURES)))),
                ("num", StandardScaler(with_mean=not dense), [len(CATEGORICAL_FEATURES)]),
            ],
            remainder="drop",
        )

    def _reg_m(yt: np.ndarray, yp: np.ndarray) -> dict[str, float]:
        err = np.abs(yt - yp)
        return {
            "mae_days": round(float(mean_absolute_error(yt, yp)), 3),
            "rmse_days": round(float(root_mean_squared_error(yt, yp)), 3),
            "r2": round(float(r2_score(yt, yp)), 4),
            "p75_abs_error_days": round(float(np.percentile(err, 75)), 3),
        }

    dummy = DummyRegressor(strategy="median").fit(X_tr, y_tr)
    dummy_m = _reg_m(y_te, dummy.predict(X_te))

    g_med = float(np.median(y_tr))
    cat_vals: dict[str, list[float]] = defaultdict(list)
    for r in train:
        cat_vals[r["category_id"]].append(r["duration_days"])
    cat_med = {k: float(np.median(v)) for k, v in cat_vals.items()}
    cat_pred_te = np.array([cat_med.get(r["category_id"], g_med) for r in test], dtype=float)
    cat_m = _reg_m(y_te, cat_pred_te)

    candidates: dict[str, Pipeline] = {
        "ridge_alpha10": Pipeline([("preprocess", _pre()), ("reg", Ridge(alpha=10.0))]),
        "gradient_boosting_reg": Pipeline(
            [
                ("preprocess", _pre(dense=True)),
                ("reg", GradientBoostingRegressor(n_estimators=100, max_depth=3, learning_rate=0.05, random_state=42)),
            ]
        ),
    }

    bench_val: dict[str, Any] = {}
    bench_test: dict[str, Any] = {"median_baseline": dummy_m, "category_median_baseline": cat_m}
    best_name, best_pipe, best_mae = "", None, 1e9
    for cname, pipe in candidates.items():
        pipe.fit(X_tr, y_tr)
        mv = _reg_m(y_va, pipe.predict(X_va))
        mt = _reg_m(y_te, pipe.predict(X_te))
        bench_val[cname] = mv
        bench_test[cname] = mt
        if mv["mae_days"] < best_mae:
            best_mae, best_name, best_pipe = mv["mae_days"], cname, pipe

    assert best_pipe is not None
    out_dir = ARTIFACTS_ROOT / "resolution_days_demo_v1"
    out_dir.mkdir(parents=True, exist_ok=True)
    model_path = out_dir / "model.joblib"
    joblib.dump(
        {
            "pipeline": best_pipe,
            "categorical_features": CATEGORICAL_FEATURES,
            "numeric_features": NUMERIC_FEATURES,
            "model_version": "resolution-days-demo-v1",
            "source_kind": SOURCE_KIND,
        },
        model_path,
    )
    art_sha = sha256_file(model_path)

    manifest = {
        "model_name": "resolution_duration_regressor",
        "model_version": "resolution-days-demo-v1",
        "selected_candidate": best_name,
        "source_kind": SOURCE_KIND,
        "label_version": "calendar_days_duration_v1",
        "feature_schema_version": "1",
        "allowed_features": ALL_SLA_COLS,
        "is_calibrated": False,
        "sample_size_train": len(train),
        "sample_size_validation": len(val),
        "sample_size_test": len(test),
        "trained_at": trained_at,
        "artifact_file": "model.joblib",
        "artifact_sha256": art_sha,
        "metrics_summary": bench_test[best_name],
        "baselines_summary": {"median_mae_days": dummy_m["mae_days"], "category_median_mae_days": cat_m["mae_days"]},
        "validation_benchmarks": bench_val,
        "test_benchmarks": bench_test,
        "enabled_in_demo": True,
        "enabled_for_production": False,
        "limitations": [
            "SYNTHETIC_DEMO ONLY — trained on 496 completed V1 rows (304 open rows excluded).",
            "Advisory duration estimate only; does not alter official SLA due dates.",
        ],
    }
    (out_dir / "manifest.json").write_text(json.dumps(manifest, indent=2), encoding="utf-8")
    return manifest


def main() -> int:
    completed_sla_rows, policy_rows, cat_to_dept, audit = _collect_source_audit()
    sla_tr, sla_va, sla_te, sla_split = _split_sla_grouped(completed_sla_rows)
    trained_at = datetime.now(UTC).isoformat()

    sla_manifest = _train_sla_breach_suite(sla_tr, sla_va, sla_te, sla_split, audit, trained_at)
    cat_manifest = _train_category_department_classifier(policy_rows, cat_to_dept, audit, trained_at)
    dur_manifest = _train_resolution_duration_regressor(sla_tr, sla_va, sla_te, trained_at)

    summary_path = ARTIFACTS_ROOT / "suite_summary.json"
    summary = {
        "trained_at": trained_at,
        "source_kind": SOURCE_KIND,
        "package_versions": {
            "python": platform.python_version(),
            "scikit_learn": sklearn.__version__,
            "scipy": scipy.__version__,
            "numpy": np.__version__,
            "joblib": joblib.__version__,
        },
        "data_audit": audit,
        "models": {
            "sla_breach_classifier": {
                "version": sla_manifest["model_version"],
                "selected": sla_manifest["selected_candidate"],
                "metrics": sla_manifest["metrics_summary"],
                "baselines": sla_manifest["baselines_summary"],
                "is_calibrated": sla_manifest["is_calibrated"],
                "artifact_sha256": sla_manifest["artifact_sha256"],
            },
            "category_department_classifier": {
                "version": cat_manifest["model_version"],
                "selected": cat_manifest["selected_candidate"],
                "total_rows_used": cat_manifest["total_rows_used"],
                "unique_categories": cat_manifest["unique_categories"],
                "metrics": cat_manifest["metrics_summary"],
                "artifact_sha256": cat_manifest["artifact_sha256"],
            },
            "resolution_duration_regressor": {
                "version": dur_manifest["model_version"],
                "selected": dur_manifest["selected_candidate"],
                "metrics": dur_manifest["metrics_summary"],
                "baselines": dur_manifest["baselines_summary"],
                "artifact_sha256": dur_manifest["artifact_sha256"],
            },
        },
    }
    summary_path.write_text(json.dumps(summary, indent=2), encoding="utf-8")
    print(json.dumps(summary, indent=2))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
