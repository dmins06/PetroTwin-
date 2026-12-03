# T45 — Dashboard Design, Wireframe & API Data Mapping

## 1. Task Information

| Field | Value |
|---|---|
| Task | T45 (Phase 5 · Dashboard Design) |
| Owner | M5 — Nguyễn Văn Sơn |
| Collaborators | M2, M3, M4 |
| Dependencies | T41 (`forecast_log`), T42 (Metric audit), T43 (API contract) |
| Implementation | `frontend/` (Next.js 15 monochrome trading terminal — sole official UI; legacy Streamlit `dashboard/` retired) |

---

## 2. Layout Wireframe

```text
+--------------------------------------------------------------------------------------+
| [Sidebar]                     |  PETROTWIN · FUEL PRICE FORECAST & MONITORING        |
| - API Base URL                |  [Status: OK] [Model: sarimax-t31-tuned-v1]          |
| - Product Selector            |  [Freshness: Brent | FX | Domestic] [Disclaimer]     |
| - Model Role (Primary/Backup) +------------------------------------------------------+
| - On-Demand / What-If Form:   |  AREA 2 · 2 KỊCH BẢN GIÁ & XÁC SUẤT SỬ DỤNG QUỸ BOG |
|   * Brent (USD/bbl)           |  +--------------------+ +--------------------+       |
|   * USD/VND rate              |  | Kịch bản 1:        | | Kịch bản 2:        |       |
|   * Target Date (+07:00)      |  | Không BOG          | | Có BOG (giả định)  |       |
|   * [Run Forecast]            |  | XX,XXX VND/L       | | XX,XXX VND/L       |       |
| - [Reconcile Actuals]         |  +--------------------+ +--------------------+       |
|                               |  [Delta: -XXX VND/L] | [P(SPEND) Progress Bar XX%]   |
|                               +------------------------------------------------------+
|                               |  AREA 1 · BIỂU ĐỒ DIỄN BIẾN THỜI GIAN                |
|                               |  - Panel A: Giá điều hành thực tế vs Chuỗi dự báo    |
|                               |    liên tục giữa kỳ (Kịch bản 1 & Kịch bản 2)        |
|                               |  - Panel B: Biến động đầu vào Brent & USD/VND        |
|                               +------------------------------------------------------+
|                               |  AREA 3 · KHUNG GIẢI THÍCH XAI (6 YẾU TỐ)            |
|                               |  - Biểu đồ đóng góp SHAP theo nhóm & Top 6 đặc trưng |
|                               |  - 6 thẻ giải thích (Brent, USD/VND, Lịch sử giá,    |
|                               |    Lý do BOG, Chênh lệch 2 kịch bản, Ghi chú ổn định)|
|                               |  - Cảnh báo: SHAP phản ánh liên hệ, KHÔNG nhân quả   |
|                               +------------------------------------------------------+
|                               |  AREA 4 · ĐỐI SOÁT ACTUAL VS FORECAST & METRIC       |
|                               |  - Live MAE / RMSE / MAPE (chỉ tính bản ghi đã khớp) |
|                               |  - Bảng đối soát độc lập T42 (24/24 MATCH)           |
|                               |  - Trạng thái chính sách Retrain có kiểm soát (T40)  |
+-------------------------------+------------------------------------------------------+
```

---

## 3. API-to-UI Data Mapping

| Dashboard Area | UI Component | API Endpoint (T43/T44) | JSON Fields Used |
|---|---|---|---|
| **Header & Health Bar** | Status badge, readiness (`/ready`), model version, freshness badges, alerts | `GET /health`, `GET /ready`, `GET /status` | `ready`, `status`, `package_id`, `primary_model_version`, `freshness.sources.*`, `alerts` |
| **Sidebar Controls** | Product dropdown (`default_products`: E10 RON95-III, E5 RON92-II, DO 0.001S-V, DO 0.05S-II), default market inputs, forecast trigger | `GET /api/v1/products`, `POST /api/v1/forecast`, `POST /api/v1/monitoring/reconcile` | `products[]`, `latest_market`, `forecasts[]` |
| **Area 1: Time-Series Chart** | Dual-panel temporal chart (Domestic actual vs continuous forecast with dynamic `unit_code` Y-axis + Brent & USD/VND) | `GET /api/v1/forecasts/history?product_id=...` | `official_actuals[]` (`effective_at_local`, `price_value`, `brent_usd_per_barrel`, `usd_vnd_rate`), `continuous_forecasts[]` (`forecasted_at_utc`, `scenario_no_bog`, `scenario_with_bog`, `actual_price`) |
| **Area 2: 2 Scenarios & BOG** | Historical forecast selector, side-by-side KPI cards, delta badge, BOG probability bar | `POST /api/v1/forecast` or selected item in `GET /api/v1/forecasts/history` | `scenario_no_bog`, `scenario_with_bog`, `bog_probability` (`p_spend`, `predicted_label`, `confidence_band`, `provisional_note`) |
| **Area 3: XAI Panel (Q1–Q6 Unified)** | Group SHAP horizontal bar chart + top-6 features + Q1–Q6 (`q1_brent_impact`..`q6_reliability_and_limitations`) + explicit unavailable banner + `specification_status` | `forecasts[i].explanation` | `status`, `unavailable_reason`, `top_driver`, `contributions_vnd`, `top_features`, `specification_status`, `answers.q1_brent_impact`..`q6_reliability_and_limitations`, `causal_interpretation` |
| **Area 4: Metrics, Breakdowns & Audit** | Live MAE/RMSE cards, `by_horizon`/`by_model_version`, reconciliation run history tab, T42 audit table (24 pooled + 96 fold + 156 product + 6 BOG) | `GET /api/v1/monitoring/metrics?product_id=...`, `GET /api/v1/monitoring/reconciliation/history` | `live_monitoring.{overall, by_horizon, by_model_version, retrain_policy}`, `runs[]`, `independent_audit_t42.{summary, price_metrics}` |
