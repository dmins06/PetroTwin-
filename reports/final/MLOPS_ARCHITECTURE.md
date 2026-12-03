# Kiến trúc MLOps (T40–T47)

## 1. Tổng hợp trạng thái các nhiệm vụ MLOps
- **T40 — Event-Driven Triggering**: `src/petrotwin/monitoring/trigger_cli.py` + `mlops.py` + `.github/workflows/petrotwin-update.yml` (đồng bộ Python `3.13` kèm bước xác minh runtime). Hỗ trợ SHA-256 fingerprint từng nguồn và chu kỳ, `file_lock` chống chạy chồng lấn, retry có giới hạn cho lỗi tạm thời, và khóa cứng `auto_retrain_on_new_data: false`.
- **T41 — Forecast Logging & Causal Reconciliation**: `src/petrotwin/monitoring/forecast_log.py` + `reconciler.py` + `src/petrotwin/db/tidb.py` + `database/mysql/005_forecast_monitoring_hardening.sql`. Bản ghi dự báo gốc bất biến; đối soát giá thực tế có kiểm tra nhân quả (`effective_at_dt >= origin_dt`) và idempotent.
- **T42 — Independent Reconciliation**: `src/petrotwin/evaluation/independent_reconciliation.py` xác minh độc lập toàn bộ bảng metrics (`0.0` sai lệch).
- **T43/T44 — API Contract & Backend**: FastAPI (`backend/app/`) với `/health`, `/ready` (kiểm tra cả model package lẫn DB `ping()`), `/status`, `/api/v1/products`, `/api/v1/forecast`, `/api/v1/forecasts/history`, `/api/v1/monitoring/metrics`, `/api/v1/monitoring/reconcile`, `/api/v1/monitoring/reconciliation/history`.
- **T45/T46 — Frontend Integration**: Next.js 15 (`frontend/`) cho Vercel và Streamlit (`dashboard/`) cho kiểm thử nội bộ.
- **T47 — E2E & Runbook**: `tests/integration/test_phase5_e2e.py` và [T47_E2E_Verification_and_Runbook.md](file:///home/dmin/PetroTwin-/docs/T47_E2E_Verification_and_Runbook.md).

## 2. Chính sách không tự động Retrain
`configs/mlops.yaml` quy định `retrain_policy.auto_retrain_on_new_data: false` và `require_human_approval: true`. Hệ thống chỉ phát cảnh báo đề xuất retrain khi sai số đối soát vượt ngưỡng; mọi quyết định huấn luyện lại đều do con người phê duyệt.
