# Model Cards — Full `data/source/` ML Suite (`SYNTHETIC_DEMO`)

> **RELEASE GATE: `SYNTHETIC_DEMO` / NOT FOR OPERATIONAL DECISIONS.**  
> All 3 models have `enabled_for_production: false`.

Trained reproducibly via [train_all_models.py](file:///d:/hackathon/hack%20fusion%20(grievance)/Hack_fusion_4/hackfusion-grievance-platform/backend/scripts/ml/train_all_models.py) using **all valid datasets in `data/source/`** (`24,800` total rows; `invalid_V3/` negative test fixtures strictly excluded).

## 1. Datasets Audited & Used

| Source | Rows | Used For | Why |
| --- | :---: | --- | --- |
| `mock_grievance_history.csv` (V1) | 800 (496 completed, 304 open) | All 3 models (496 completed for SLA & duration; all 800 for category) | Only file with real `resolution_date` outcomes |
| `HackFusion_Policy_Updates/V2/policy_cases.csv` | 8,000 (`NEW`/`OPEN`) | `category_department_classifier` | Real `complaint_text → category_id` labels; **no `resolution_date`** |
| `HackFusion_Policy_Updates/V3/policy_cases.csv` | 8,000 (`NEW`/`OPEN`) | `category_department_classifier` | Real `complaint_text → category_id` labels; **no `resolution_date`** |
| `HackFusion_Policy_Updates/V4/policy_cases.csv` | 8,000 (`NEW`/`OPEN`) | `category_department_classifier` | Real `complaint_text → category_id` labels; **no `resolution_date`** |
| `V2/V3/V4` `grievance_category_master.csv`, `department_directory.csv`, `local_rules.csv` | 40/50/60 cats, 28 depts, 160/200/240 rules | Policy lookup & derived dept mapping | Deterministic policy truth |
| `invalid_V3/*.csv` | 4 negative fixtures | **Excluded** | Atomic rollback test cases, not training data |

- Unique `complaint_text` strings across `V1+V2+V3+V4`: **4,564** (`0` overlap across grouped splits).
- **Important constraint:** The 24,000 `policy_cases.csv` rows have **only `state` = `NEW` or `OPEN`** and **no `resolution_date`**. They were **never** used to fabricate SLA-breach or duration labels.

---

## 2. Model Suite Summary (All Artifacts SHA-256 Verified, Stored Outside Git)

### A. `sla_breach_classifier` (`sla-breach-suite-demo-v2`)
- **Path:** `data/processed/ml_artifacts/sla_breach_demo_v2/model.joblib` (`5ab88293...`)
- **Winner:** `logreg_alpha1.0` (selected on validation over `logreg_alpha4.0`, `random_forest`, `gradient_boosting`) + sigmoid calibration.
- **Data:** `496` completed V1 rows (`297` train / `99` val / `100` test, `0` text-group overlap).
- **Holdout Test Metrics (`n=100`):** PR-AUC **`0.7499`**, ROC-AUC **`0.5810`**, Brier **`0.2284`**, Precision **`0.7326`**, Recall **`0.9000`**, F1 **`0.8077`**, Accuracy (secondary) **`0.7000`** (thr `0.425`).
- **Baselines:** Majority (`PR-AUC 0.7000`, `Brier 0.3000`); Shrunk category/dept rate (`PR-AUC 0.7733`, `ROC-AUC 0.5857`, `Brier 0.2112`).

### B. `category_department_classifier` (`category-dept-tfidf-demo-v1`)
- **Path:** `data/processed/ml_artifacts/category_dept_demo_v1/model.joblib` (`f5280c42...`)
- **Winner:** `tfidf_word_logreg` (selected on validation over `tfidf_complement_nb` and `tfidf_char_word_logreg`).
- **Data:** **ALL `24,800` rows** across `V1+V2+V3+V4` covering **all `60` categories (`C001`–`C060`)** (`GroupShuffleSplit` on normalized `complaint_text`, `0` overlap).
- **Holdout Test Metrics:** Top-1 Accuracy **`1.0000`**, Top-3 Accuracy **`1.0000`**, Macro-F1 **`1.0000`**, Weighted-F1 **`1.0000`**, Derived Dept Accuracy **`0.9333`**.
- **Caveats:**
  - `1.0000` reflects clean synthetic phrasing templates — do **not** expect 100% on real noisy citizen free-text in Marathi/Hindi/English.
  - The 6.7% department gap is caused by taluka-level `local_rules.csv` overrides; deterministic Category Master + `local_rules.csv` always execute after ML suggestion.

### C. `resolution_duration_regressor` (`resolution-days-demo-v1`)
- **Path:** `data/processed/ml_artifacts/resolution_days_demo_v1/model.joblib` (`8fa04309...`)
- **Winner:** `gradient_boosting_reg` (selected on validation over `ridge_alpha10`).
- **Data:** `496` completed V1 rows (`297` train / `99` val / `100` test, `0` text-group overlap).
- **Holdout Test Metrics:** MAE **`3.287 days`**, RMSE **`3.799 days`**, R² **`-0.0195`**, p75 abs error **`4.361 days`** (vs simple median baseline MAE **`3.18 days`** / category median **`3.53 days`**).
- **Takeaway:** On this small synthetic sample, the median baseline slightly outperforms ML regression.

## 3. Environment
- Python `3.14.3`, `scikit-learn 1.10.0`, `scipy 1.18.1`, `numpy 2.5.5`, `joblib 1.6.0`.
- Full combined JSON summary: `data/processed/ml_artifacts/suite_summary.json`.
