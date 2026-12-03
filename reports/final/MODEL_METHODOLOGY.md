# Phương pháp Mô hình hóa (Model Methodology)

## 1. Bài toán dự báo
Dự báo giá bán lẻ xăng dầu kỳ điều hành kế tiếp (`horizon = 1`, múi giờ `Asia/Ho_Chi_Minh`, đơn vị `VND/liter`) cho 4 mặt hàng mục tiêu:
- `gasoline_e10_ron95_iii` (Xăng E10 RON95-III)
- `gasoline_e5_ron92_ii` (Xăng E5 RON92-II)
- `diesel_0001s_v` (Dầu DO 0,001S-V)
- `diesel_005s_ii` (Dầu DO 0,05S-II)

## 2. Luồng suy luận & Dự phòng (Inference Workflow)

```mermaid
flowchart TD
    IN["Market Inputs\n(Brent · USD/VND · Domestic History)"] --> CHK{"Kiểm tra dữ liệu & lịch sử\n(len(group) >= min_train_samples)"}
    CHK -->|Đủ lịch sử| SAR["Primary: SARIMAX tuned\n(sarimax-t31-tuned-v1)"]
    CHK -->|Thiếu lịch sử (VD: E10)| FB["Fallback: naive_persistence\nused_fallback=true · fallback_reason=insufficient_history"]
    IN --> XGB["Backup: XGBoost tuned\n(xgboost-t31-tuned-v1)"]
    IN --> BOG["BOG Probability P(SPEND)\n(Logistic Regression · Provisional)"]
    SAR --> SCEN["Scenario 1 (No-BOG) vs Scenario 2 (With-BOG)\n(Giả định minh họa nếu đủ mẫu SPEND lịch sử)"]
    XGB --> XAI["TreeSHAP Attribution (Phi nhân quả)\nKhóa >=2026 -> status=unavailable"]
```

## 3. Nguyên tắc khoa học bắt buộc
1. **Fallback minh bạch**: `gasoline_e10_ron95_iii` thuộc `fit_failure_products` trong `petrotwin-m4-v1` do lịch sử trước năm 2026 ngắn hơn `min_train_samples` (`src/petrotwin/models/sarimax/model.py:227-230`). Hệ thống trả rõ `used_fallback: true` và `fallback_reason: "insufficient_history"` ở API, đồng thời hiển thị cảnh báo nổi bật trên cả Streamlit và Next.js.
2. **BOG tách bạch giả định vs thực tế**: Kịch bản 2 chỉ mang tính minh họa dựa trên trung vị chi quỹ BOG lịch sử; khi sản phẩm không đủ mẫu chi lịch sử (`gasoline_e10_ron95_iii`, `diesel_0001s_v`), API trả `available: false` (`predicted_price: null`). `calibration_verified = false` luôn được công bố.
3. **XAI phi nhân quả & Khóa 2026**: TreeSHAP diễn giải đóng góp đặc trưng của mô hình (không phải quan hệ nhân quả). Với kỳ `>= 2026-01-01`, khóa `final_test` ngăn tạo SHAP giả (`status = "unavailable"`), không viết lại timestamp.
