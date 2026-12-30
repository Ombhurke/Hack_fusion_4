# Model Card — `sla_breach_classifier` (`sla-breach-logreg-demo-v1`)

> **RELEASE GATE: `SYNTHETIC_DEMO` / NOT FOR OPERATIONAL DECISIONS.**  
> Production ML scoring is **DISABLED** (`enabled_for_production: false`).

## 1. Model Overview

- **Model name / version:** `sla_breach_classifier` / `sla-breach-logreg-demo-v1`
- **Algorithm:** `scikit-learn 1.10.0` `Pipeline(ColumnTransformer(OneHotEncoder + StandardScaler) -> LogisticRegression(alpha=1.0, class_weight="balanced"))` + validation-slice sigmoid (Platt) calibration
- **Selected candidate:** `logreg_tabular_c1.0` (tabular only — `include_text: false`, chosen over TF-IDF text variants strictly on validation PR-AUC and Brier score)
- **Label version:** `calendar_days_approx_v1` (`(resolution_date - submission_date).days > sla_days`)
- **Feature schema version:** `1`
- **Source kind:** `SYNTHETIC_DEMO`
- **Artifact checksum (SHA-256):** `439380e89ab3b8e0059b5e5d8e6ebbb9ea2394d5aa9a6e33999725e6c5feea9a` (stored outside git in `data/processed/ml_artifacts/sla_breach_demo_v1/model.joblib`)
- **Runtime environment:** Python `3.14.3`, `scikit-learn 1.10.0`, `scipy 1.18.1`, `numpy 2.5.5`, `joblib 1.6.0`

## 2. Dataset & Provenance Audit

| File | Rows | SHA-256 |
| --- | --- | --- |
| `data/source/mock_grievance_history.csv` | 800 (496 completed, 304 open excluded) | `00a03b24fe1d1cda4630ebc23340635d2a2e28ad7fb8815a0281cbfd9db743fc` |
| `data/source/grievance_category_master.csv` | 30 | `ac714449c71c80307ecf78e875aa6547b3106a4b5c87abfb91d4934be4cb8e05` |
| `data/source/department_directory.csv` | 20 (all `is_real_contact=false`) | `df3d758d078cf02eedb2560e474d8bfd5b98200c958c9d742bbfeae731776114` |

- Referential integrity: **0** orphan category IDs, **0** orphan department IDs, **0** duplicate grievance IDs.
- Sensitive / identity-hidden rows: **127** total, **0** marked `ai_auto_closed`.
- Repeated complaint texts: **690** unique strings across 800 rows (**100** repeated groups covering **210** rows).
- Nanded taluka rows: **35 / 800** total — insufficient for reliable ward-level accuracy or demand forecasting.
- Completed-case duration: median **7.0 d**, mean **6.93 d**, p75 **10.0 d**, p90 **12.5 d**.
- Calendar-day SLA breach rate: **324 / 496 (65.32%)**.

## 3. Feature & Leakage Controls

- **Allowed as-of-submission features:** `category_id`, `subcategory`, `department_id`, `broad_location_taluka`, `broad_location_locality`, `priority`, `sla_days`, `submission_weekday`, `submission_month`, `submission_season`.
- **Forbidden leakage fields (strictly excluded):** `resolution_date`, `resolution_text`, `citizen_feedback`, `status`, `resolution_actor`, `ai_auto_closed`, `data_origin`, `sensitive`, `identity_hiding`.
- **Protected attributes:** `sensitive` and `identity_hiding` are enforced as deterministic gates outside the model and never fed into inference to lower/bypass safety.

## 4. Split Strategy

- **Strategy:** `chronological_by_group_earliest_submission_date`
- **Repeated-text group overlap across splits:** **0**
- **Partition sizes:** Train `n=297` (positive rate `0.6566`, dates `2024-01-08`..`2026-09-24`), Validation `n=99` (`0.5960`, `2025-08-08`..`2026-10-11`), Test `n=100` (`0.7000`, `2026-03-06`..`2026-10-30`).
- **Caveat on date overlap:** Because repeated complaint templates span 2024–2026, keeping template groups intact prevents text leakage while causing some calendar date overlap between earlier-origin groups and later splits.

## 5. Measured Evaluation Results (Holdout Test Set, `n=100`)

| Model / Baseline | PR-AUC | ROC-AUC | Brier Score | Precision | Recall | F1 | Accuracy (secondary) | Threshold |
| --- | --- | --- | --- | --- | --- | --- | --- | --- |
| Majority class baseline | 0.7000 | — | 0.3000 | — | — | — | — | 0.500 |
| Shrunk category/dept breach rate (`m=5`) | **0.7733** | **0.5857** | **0.2112** | — | — | — | — | val-tuned |
| Deterministic SLA risk v1 (at intake) | — | — | — | — | — | **0.8383** | — | rule |
| **`sla-breach-logreg-demo-v1` (calibrated)** | **0.7494** | **0.5810** | **0.2283** | **0.7349** | **0.8714** | **0.7974** | **0.6900** | **0.450** |

- **Calibration:** Validation-slice sigmoid calibration improved validation Brier score from `0.2432` to `0.2220` (`is_calibrated: true`).
- **Key honest finding:** On this small 496-row synthetic dataset, the shrunk historical breach-rate baseline (`PR-AUC 0.7733`, `Brier 0.2112`) and deterministic SLA risk engine (`F1 0.8383`) **outperform** LogisticRegression on holdout test metrics. Therefore, this ML model is kept strictly in **`SYNTHETIC_DEMO`** read-only mode to demonstrate end-to-end pipeline, calibration, provenance, and agent integration—NOT promoted to production.

## 6. What We Can vs. Cannot Predict Today

**Supported now (read-only advisory):**
- Case-level SLA breach risk (authoritative deterministic SLA clock + experimental `SYNTHETIC_DEMO` ML probability).
- k-suppressed locality/category hotspot aggregations (excluding sensitive/identity-hiding cases).
- Candidate preventive inspection recommendations (human-reviewed, never auto-dispatched).
- Live department backlog & load pressure (deterministic counts).
- Same-incident candidate grouping (structural matcher, never merges citizen references).

**Deferred / Not supported with current dataset:**
- **Time-series demand forecast:** Returns `INSUFFICIENT_DATA` (only 35 Nanded-taluka synthetic rows).
- **Photo fraud / anti-spoofing ML:** No image evidence exists in the 800-row CSV.
- **Contractor performance ML:** Synthetic contractor workbook has 18 sample rows/sheet only.
- **Supervised category suggestion ML:** 30 imbalanced classes / 800 rows; covered by existing intake LLM + retrieval.

## 7. Production Activation Requirements

1. Approved, anonymized operational dataset with verified official `sla_due_at` / `resolved_at` outcomes (working-day SLA calendar).
2. Sufficient jurisdictional coverage (including Nanded wards/assets) and strict temporal holdout without overlap.
3. Demonstrated lift over shrunk historical rate and deterministic SLA baseline across PR-AUC, Brier score, and subgroup fairness.
4. Owner / engineering sign-off updating `enabled_for_production`.
