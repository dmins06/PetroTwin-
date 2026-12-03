# T33 — Supplementary Specification: XAI Question 6 (`q6_reliability_and_limitations`)

## 1. Governance & Provenance Classification

| Section | Classification | Reference |
|---|---|---|
| **Original Requirement (Q1–Q5)** | Original Repository Specification | `docs/T20_Time_Series_Problem_Specification.md` (Section 9) |
| **Supplementary Specification (Q6)** | Newly Proposed Supplementary Spec | `docs/T33_Q6_Specification.md` (this document) |
| **Implementation Decision** | Adopted for T33 / T43 / T44 / T45 | `src/petrotwin/models/explainability/explanation_layer.py`, `backend/app/schemas.py`, `backend/app/service.py` |

### 1.1 Original Requirement (Q1–Q5)
Repository audit of `docs/T20_Time_Series_Problem_Specification.md` (Section 9, lines 245–260) confirms **5 explicitly specified XAI question categories** and **no original definition of a 6th question**:
1. `q1_brent_impact` — Direction and magnitude of Brent crude oil price attribution.
2. `q2_usd_vnd_impact` — Direction and magnitude of USD/VND exchange-rate attribution.
3. `q3_historical_price_impact` — Contribution of domestic retail price history and prior adjustment cycles.
4. `q4_bog_usage_reason` — Factors and probability signals associated with BOG (`P(SPEND)`).
5. `q5_scenario_difference` — Explicit comparison and numeric delta between Scenario 1 (No BOG) and Scenario 2 (With BOG).

### 1.2 Supplementary Specification (Q6)
To satisfy the 6-question XAI contract without fabricating or duplicating Q1–Q5 (and without misrepresenting T20's original scope), this supplementary specification formally defines **Q6 (`q6_reliability_and_limitations`)**, anchored in Section 9.4 (*Methodology & Uncertainty Limits*) of `docs/T20_Time_Series_Problem_Specification.md`.

### 1.3 Implementation Decision
- `build_automated_explanation(...)` emits **all 6 unified keys** (`q1_brent_impact` through `q6_reliability_and_limitations`).
- `specification_status` transparently distinguishes `original_verified_questions` (5) from `supplementary_questions` (1), sets `q6_spec_source = "supplementary_specification"`, `q6_spec_doc = "docs/T33_Q6_Specification.md"`, and `t33_completion_status = "DONE_WITH_SUPPLEMENTARY_Q6"`.
- **No calibrated statistical uncertainty claim:** Q6 reports operational input reliability, fallback usage, historical support, and model governance limits. It **never** claims calibrated prediction intervals or statistical confidence bounds.

---

## 2. Formal Specification of Q6 (`q6_reliability_and_limitations`)

### 2.1 Question Wording
- **Vietnamese:** *"Mức độ tin cậy dữ liệu đầu vào, hỗ trợ lịch sử và giới hạn mô hình cho kỳ dự báo này như thế nào?"*
- **English:** *"What is the input data reliability, historical support, and model limitation profile for this forecast?"*

### 2.2 Business & Operational Purpose
Forecast consumers (analysts, operators, and researchers) must be able to judge whether a given prediction was produced under normal conditions or degraded conditions — specifically whether:
- the price model fell back to naive persistence (`used_fallback=True`),
- Brent or USD/VND observations are stale (`brent_age_days`, `fx_age_days`, `any_data_stale`),
- the product lacks historical BOG spending support (`scenario_with_bog.available=False`),
- BOG probability calibration remains unverified (`calibration_verified=False`), or
- local TreeSHAP attribution is unavailable (e.g., locked for `>=2026` events under T33/T35 development lock).

### 2.3 Exact Grounded Runtime Inputs (`reliability_context`)
Every statement in `q6_reliability_and_limitations` must be derived strictly from the following runtime fields (never fabricated):

| Input Field | Type | Source | Meaning |
|---|---|---|---|
| `used_fallback` | `bool \| None` | `price_preds["used_fallback"]` | Whether the price model fell back (e.g., naive persistence) |
| `fallback_reason` | `str \| None` | `price_preds["fallback_reason"]` | Reason for fallback when `used_fallback=True` |
| `data_freshness` | `dict \| None` | `compute_data_freshness(...)` | Contains `any_stale` (`bool`), `sources.brent.age_days`, `sources.fx.age_days`, `sources.domestic_fuel.age_days` |
| `brent_age_days` | `float \| None` | `data_freshness` or input snapshot | Age (days) of latest Brent observation |
| `fx_age_days` | `float \| None` | `data_freshness` or input snapshot | Age (days) of latest USD/VND observation |
| `any_data_stale` | `bool \| None` | `data_freshness["any_stale"]` | Whether any market/domestic source exceeds configured freshness threshold |
| `scenario_with_bog_available` | `bool \| None` | `scenario_row` / `scenario_with_bog.available` | Whether sufficient historical BOG spending samples exist for Scenario 2 |
| `calibration_verified` | `bool` | `bog_probability.calibration_verified` (always `False` in `petrotwin-m4-v1`) | Whether `P(SPEND)` calibration has been independently verified |
| `shap_available` | `bool` | TreeSHAP execution status | `True` when genuine TreeSHAP ran; `False` when locked (`>=2026`) or unavailable |
| `shap_unavailable_reason` | `str \| None` | TreeSHAP lock/error message | Explicit reason when `shap_available=False` |
| `stability` | `dict \| None` | `reports/t33/fold_rank_stability.json` | Cross-fold expanding Spearman rank correlation (`mean_spearman_rho`) |

### 2.4 Explanation Synthesis Logic
1. **Model Execution / Fallback Status:**
   - If `used_fallback is True`: disclose fallback mode and `fallback_reason` (if present).
   - If `used_fallback is False`: state direct model prediction was used.
   - If unknown/omitted: state fallback metadata was not provided.
2. **Input Data Freshness:**
   - Report `brent_age_days` and `fx_age_days` when available, and explicitly flag stale inputs if `any_data_stale is True`.
   - If freshness metadata is unavailable, state that explicitly rather than assuming fresh data.
3. **Historical BOG Support & Calibration:**
   - State whether Scenario 2 (`scenario_with_bog_available`) is supported by historical positive BOG spending samples or unavailable due to insufficient history.
   - Explicitly state `calibration_verified=False` (provisional BOG probability model; not calibrated).
4. **TreeSHAP Availability & Fold Rank Stability:**
   - If `shap_available=True`: report TreeSHAP status as available and include `mean_spearman_rho` from `stability` when present.
   - If `shap_available=False`: explicitly disclose `shap_unavailable_reason` (e.g., T33/T35 2026 development lock) and confirm zero fabricated SHAP values were substituted.
5. **Non-Causal & Non-Calibrated Uncertainty Caveat:**
   - Always close with an explicit statement that SHAP reflects model feature associations (not causal effects) and that this summary describes operational data/model limits rather than calibrated statistical uncertainty intervals.

### 2.5 Output Schema Contract
```json
{
  "specification_status": {
    "original_verified_questions": [
      "q1_brent_impact",
      "q2_usd_vnd_impact",
      "q3_historical_price_impact",
      "q4_bog_usage_reason",
      "q5_scenario_difference"
    ],
    "supplementary_questions": [
      "q6_reliability_and_limitations"
    ],
    "verified_questions": [
      "q1_brent_impact",
      "q2_usd_vnd_impact",
      "q3_historical_price_impact",
      "q4_bog_usage_reason",
      "q5_scenario_difference",
      "q6_reliability_and_limitations"
    ],
    "unresolved_questions": [],
    "verified_count": 6,
    "unresolved_count": 0,
    "q6_spec_source": "supplementary_specification",
    "q6_spec_doc": "docs/T33_Q6_Specification.md",
    "t33_completion_status": "DONE_WITH_SUPPLEMENTARY_Q6"
  },
  "answers": {
    "q1_brent_impact": "...",
    "q2_usd_vnd_impact": "...",
    "q3_historical_price_impact": "...",
    "q4_bog_usage_reason": "...",
    "q5_scenario_difference": "...",
    "q6_reliability_and_limitations": "..."
  }
}
```

### 2.6 Missing-Data & Degraded-Mode Behavior
- **TreeSHAP unavailable (`>=2026` lock or runtime error):**
  - `explanation.status = "unavailable"`, `contributions_vnd = {}`, `top_features = []`, `base_value = null`, `y_pred_explained = null`, `top_driver = null`.
  - `q1_brent_impact`, `q2_usd_vnd_impact`, `q3_historical_price_impact` explicitly state that local TreeSHAP attribution is unavailable (with `unavailable_reason`) — zero fabricated numbers.
  - `q4_bog_usage_reason`, `q5_scenario_difference`, and `q6_reliability_and_limitations` are still populated honestly from BOG, Scenario, and reliability metadata.
- **Missing `reliability_context`:**
  - `build_automated_explanation(...)` remains backward-compatible when `reliability_context=None`, inferring `shap_available` from `feature_rows`, `scenario_with_bog_available` from `scenario_row`, and defaulting `calibration_verified=False`.

### 2.7 Explicit Limitations
- Does **not** provide calibrated statistical prediction intervals or conformal bounds.
- Does **not** establish economic or regulatory causality (`causal_interpretation = False`).
- Inherits `petrotwin-m4-v1` development-stage limitations (`production_ready = False`, `final_test_locked = True`, `bog_calibration_verified = False`, `pre_bog_formula_verified = False`).

### 2.8 Acceptance Criteria
1. `specification_status` contains all 9 required metadata fields with `verified_count == 6`, `unresolved_count == 0`, `q6_spec_source == "supplementary_specification"`, and `t33_completion_status == "DONE_WITH_SUPPLEMENTARY_Q6"`.
2. `answers` contains the exact unified keys `q1_brent_impact` .. `q6_reliability_and_limitations` across both `explanation_layer.py` and `POST /api/v1/forecast`.
3. No `"q1_top_driver"` remapping or silent 2026→2025 SHAP proxy timestamp rewrite exists anywhere in the backend.
4. `q6_reliability_and_limitations` never claims calibrated statistical uncertainty or causal proof.

### 2.9 Verification & Test Requirements
- **Unit (`tests/unit/test_t31_t35_remediation.py`):** Verify `build_automated_explanation` returns `DONE_WITH_SUPPLEMENTARY_Q6`, `verified_count == 6`, `unresolved_count == 0`, `q6_spec_source == "supplementary_specification"`, and grounded `q6_reliability_and_limitations`.
- **Backend & XAI Integrity (`tests/unit/test_backend_xai_integrity.py`):** Verify both pre-2026 (`status == "available"`) and 2026 (`status == "unavailable"`) API forecasts emit unified Q1–Q6, honest `specification_status`, zero timestamp rewrite, and zero fabricated SHAP values.

### 2.10 Dashboard Presentation (T45/T46)
- Render Area 3 expanders using the exact unified keys `q1_brent_impact` .. `q6_reliability_and_limitations`.
- Display a transparent badge on Q6 indicating *"Supplementary Spec (`docs/T33_Q6_Specification.md`)"* and always display the non-causal disclaimer (`causal_interpretation = False`).
- When `explanation.status == "unavailable"`, display an explicit info/warning banner with `unavailable_reason` instead of empty or fabricated SHAP charts, while still rendering Q4, Q5, and Q6.
