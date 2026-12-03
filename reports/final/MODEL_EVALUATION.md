# Đánh giá Mô hình & Kiểm toán Độc lập (Model Evaluation)

## 1. Kết quả kiểm toán độc lập T42 (`independent_reconciliation`)
Thực thi lại trực tiếp trên `/usr/bin/python3.13` (`Python 3.13.15`):
- **Trạng thái tổng thể**: `PASS` (`tolerance = 0.0001`)
- **Tính toàn vẹn OOF**: `6.192` dòng, `unique_horizons = [1]`, `max_effective_at_local = 2025-12-31 15:00:00+07:00`, `locked_test_cutoff = 2026-01-01 00:00:00+07:00`.
- **Vi phạm**: `cutoff_violations = 0`, `origin_causality_violations = 0`, `duplicate_key_count = 0`, `fold_boundary_violations = 0`, `bog_duplicate_key_count = 0`.
- **Đối khớp chỉ số**:
  - Pooled price metrics: `24/24` khớp (`max_mae_diff = 0.0`, `max_rmse_diff = 0.0`, `max_mape_diff = 0.0`).
  - Per-fold metrics: `96/96` khớp (`max_mae_diff = 0.0`).
  - Per-product metrics: `156/156` khớp (`max_mae_diff = 0.0`).
  - BOG metrics: `6/6` khớp (`max_brier_diff = 0.0`, `max_log_loss_diff = 0.0`).
  - M3/M4 baseline consistency: `8/8 MATCH` (`max_mae_diff = 0.0`).

## 2. Kết quả suy luận thực tế trên 4 mặt hàng mục tiêu (`petrotwin-m4-v1`, Primary SARIMAX)

| Mặt hàng | Kịch bản 1 No-BOG (VND/L) | Fallback | Kịch bản 2 With-BOG (VND/L) | `P(SPEND)` | Ghi chú xác minh |
|---|---:|---|---:|---:|---|
| `gasoline_e10_ron95_iii` | `18.800,0` | `True` (`insufficient_history`) | `Chưa khả dụng` | `0,0168%` | Lịch sử ngắn; hiển thị cảnh báo fallback |
| `gasoline_e5_ron92_ii` | `20.961,58` | `False` | `19.911,58` (giả định `-1.050`) | `0,0225%` | SARIMAX trực tiếp + kịch bản BOG minh họa |
| `diesel_0001s_v` | `19.908,2` | `False` | `Chưa khả dụng` | `0,0084%` | SARIMAX trực tiếp; thiếu mẫu chi BOG lịch sử |
| `diesel_005s_ii` | `19.266,7` | `False` | `18.966,7` (giả định `-300`) | `0,0083%` | SARIMAX trực tiếp + kịch bản BOG minh họa |

## 3. Giới hạn trung thực
- Tập `final_test` năm 2026 vẫn bị khóa hoàn toàn (`final_test_locked = True`, `production_ready = False`).
- Không có dữ liệu chi Quỹ BOG trong giai đoạn validation 2024–2025 (`calibration_verified = False`).
