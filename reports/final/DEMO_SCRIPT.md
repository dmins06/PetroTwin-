# Kịch bản Demo Đồ án (Demo Script)

1. **Kiểm tra trạng thái hệ thống (2 phút)**:
   - Mở tab **Sức khỏe hệ thống** (hoặc gọi `GET /health` và `GET /ready`): chỉ rõ gói `petrotwin-m4-v1` đã xác minh SHA-256, kết nối DB đạt `ready = true`, chính sách `auto_retrain_on_new_data: false`.
2. **Tổng quan & Chất lượng dữ liệu (2 phút)**:
   - Mở tab **Tổng quan** và **Chất lượng dữ liệu**: trình bày giá bán lẻ 4 mặt hàng mục tiêu, giá Brent (EIA/FRED), tỷ giá USD/VND (Algolab · SBV) và cảnh báo độ trễ dữ liệu (`StaleDataBanner`) nếu có.
3. **Chạy dự báo hợp nhất 4 mặt hàng & Minh bạch Fallback (4 phút)**:
   - Nhấn **Chạy dự báo 4 mặt hàng** với Primary (`SARIMAX`).
   - Mở tab **So sánh 4 mặt hàng** và **Dự báo giá**:
     - Chỉ rõ 3 mặt hàng (`gasoline_e5_ron92_ii`, `diesel_0001s_v`, `diesel_005s_ii`) chạy SARIMAX trực tiếp.
     - Chỉ rõ `gasoline_e10_ron95_iii` kích hoạt `used_fallback = true` (`fallback_reason = "insufficient_history"`) kèm banner cảnh báo màu vàng — minh họa tính trung thực khoa học, không che giấu giới hạn dữ liệu.
4. **Phân tích Quỹ BOG & Giải thích XAI Q1–Q6 (4 phút)**:
   - Mở tab **Quỹ bình ổn (BOG)**: phân biệt Kịch bản 1 (No-BOG) vs Kịch bản 2 (With-BOG giả định minh họa) và `calibration_verified = false`.
   - Mở tab **Giải thích XAI (Q1–Q6)**: trình bày 6 nhóm câu hỏi, nhấn mạnh Q6 bổ sung (`DONE_WITH_SUPPLEMENTARY_Q6`), giải thích phi nhân quả, và cơ chế khóa TreeSHAP cho kỳ `>= 2026` (`status = "unavailable"`, không bịa giá trị SHAP).
5. **Đối soát & Kiểm toán độc lập T42 (3 phút)**:
   - Mở tab **Hiệu năng mô hình** và **Đối soát thực tế**: trình bày kết quả kiểm toán T42 (`PASS`, `0.0` sai lệch trên `6.192` dòng OOF, `0` vi phạm cutoff/causality).
