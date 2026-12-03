# Đường ống Dữ liệu (Data Pipeline) — PetroTwin

## 1. Nguồn dữ liệu chính thức
- **Giá dầu thô Brent**: EIA / FRED (`data/raw/brent_crude_prices.csv`).
- **Tỷ giá USD/VND**: Tỷ giá trung tâm NHNN (SBV) qua nguồn Algolab (`data/raw/usd_vnd_rates.csv`). Không sử dụng Vietcombank.
- **Giá bán lẻ xăng dầu trong nước**: COMECO collector (`data/raw/comeco_fuel_prices.csv`, `data/raw/data_price_petro.csv`). Không thêm PVOIL/VietFuel làm fallback ngoài đặc tả.

## 2. Luồng xử lý End-to-End

```mermaid
flowchart LR
    C["Collectors\n(brent.py · fx.py · comeco.py)"] --> R["Raw CSV\ndata/raw/*.csv"]
    R --> V["Validation & Quality Audit\n(schema · range · dedup · timezone)"]
    V --> P["Processed Immutable Snapshot\ndata/processed/runs/<run_id>"]
    P --> F["Feature Engineering\n(lags · rolling · brent_vnd · causal alignment)"]
    F --> M["Inference & Reconciliation\n(petrotwin-m4-v1 · T40/T41)"]
```

## 3. Đảm bảo chất lượng & Chống rò rỉ dữ liệu
- **Chống look-ahead leakage**: Chỉ sử dụng quan sát thị trường có `observation_date` trước hoặc tại mốc cắt nhân quả của kỳ điều hành (`cutoff_violations = 0`, `origin_causality_violations = 0` trong kiểm toán T42 trên 6.192 dòng OOF).
- **Quản lý độ trễ (Freshness)**: `compute_data_freshness()` theo dõi tuổi dữ liệu của Brent (ngưỡng 5 ngày), FX (ngưỡng 5 ngày), và giá trong nước (ngưỡng 14 ngày), hiển thị cảnh báo `Stale Data` ở API và Frontend.
- **Tài sản lịch sử được bảo vệ**: Thư mục `data/` và tập `final_test` (`>= 2026-01-01`) không bị sửa đổi trong suốt quá trình phát triển Phase 5.
