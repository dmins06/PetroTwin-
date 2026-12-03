# Tài liệu API — PetroTwin FastAPI Backend

## 1. Hợp đồng chung
- **Framework**: FastAPI (`backend/app/main.py`, `backend/app/schemas.py`, `backend/app/service.py`).
- **Header theo dõi**: Mọi response đều đính kèm `X-Request-ID`.
- **CORS**: Cấu hình qua biến môi trường `PETROTWIN_CORS_ORIGINS` (nhiều origin phân tách bằng dấu phẩy; mặc định `*` cho dev).
- **Định dạng lỗi chuẩn** (`400`, `422`, `500`, `503`):
  ```json
  {"error": {"code": "SERVICE_UNAVAILABLE", "message": "...", "details": {}}}
  ```
  *(Lỗi `500` không bao giờ lộ stack trace nội bộ.)*

## 2. Danh sách Endpoints

| Method | Path | Mô tả | Status Codes |
|---|---|---|---|
| `GET` | `/health` | Trạng thái tiến trình, phiên bản gói mô hình, `dataset_run_id`, `any_data_stale` | `200` |
| `GET` | `/ready` | Kiểm tra sẵn sàng gói `petrotwin-m4-v1` + kiểm tra kết nối DB (`store.ping()`) | `200`, `503` |
| `GET` | `/status` | Tổng hợp health, freshness, log summary, registry, retrain gate, alerts | `200` |
| `GET` | `/api/v1/products` | Danh sách sản phẩm, 4 `default_products` và thị trường mới nhất | `200` |
| `POST` | `/api/v1/forecast` | Dự báo hợp nhất (No-BOG, With-BOG giả định, `p_spend`, `used_fallback`, `fallback_reason`, Q1–Q6) | `200`, `400`, `422`, `503` |
| `GET` | `/api/v1/forecasts/history` | Chuỗi giá chính thức lịch sử + nhật ký dự báo `forecast_log` | `200` |
| `GET` | `/api/v1/monitoring/metrics` | Chỉ số giám sát trực tiếp (`overall`, `by_product`, `by_horizon`, `by_model_version`) + kiểm toán T42 | `200` |
| `POST` | `/api/v1/monitoring/reconcile` | Chạy đối soát nhân quả dự báo vs giá chính thức | `200`, `422` |
| `GET` | `/api/v1/monitoring/reconciliation/history` | Lịch sử các phiên đối soát | `200` |
