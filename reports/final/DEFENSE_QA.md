# Bộ Câu hỏi & Trả lời Bảo vệ Đồ án (Defense Q&A)

1. **Hỏi: Vì sao Xăng E10 RON95-III sử dụng fallback `naive_persistence` thay vì SARIMAX?**
   - **Trả lời**: Tại `src/petrotwin/models/sarimax/model.py` (dòng 227–230), SARIMAX yêu cầu tối thiểu `min_train_samples` quan sát trước năm 2026 để ước lượng tham số ổn định. Xăng E10 RON95-III có chuỗi lịch sử ngắn hơn ngưỡng này nên được ghi nhận vào `fit_failure_products` với lý do `insufficient_history`. Thay vì chèn dữ liệu giả hay sửa gói mô hình M4, PetroTwin trả rõ `used_fallback: true` và `fallback_reason: "insufficient_history"` ở API và hiển thị cảnh báo trực tiếp trên giao diện.

2. **Hỏi: Hệ thống bảo vệ chống data leakage (rò rỉ dữ liệu tương lai) bằng cách nào?**
   - **Trả lời**: Tập `final_test` (`>= 2026-01-01`) bị khóa hoàn toàn khỏi huấn luyện, tuning, chọn mô hình và TreeSHAP. Công cụ kiểm toán độc lập T42 (`independent_reconciliation.py`) xác minh `6.192` dòng OOF với `max_effective_at_local = 2025-12-31 15:00:00+07:00`, `cutoff_violations = 0`, `origin_causality_violations = 0`, và `fold_boundary_violations = 0`.

3. **Hỏi: TreeSHAP có chứng minh nguyên nhân tăng/giảm giá xăng dầu không?**
   - **Trả lời**: Không. TreeSHAP chỉ là đóng góp đặc trưng (feature attribution) theo mô hình cây dự phòng XGBoost (`causal_interpretation = false`), không phải quan hệ nhân quả kinh tế. Với các kỳ `>= 2026`, hệ thống trả `status = "unavailable"` thay vì viết lại timestamp hay tạo SHAP giả.

4. **Hỏi: Vì sao `auto_retrain_on_new_data` được đặt cố định là `false`?**
   - **Trả lời**: Để tránh trôi mô hình ngoài kiểm soát hoặc huấn luyện đè lên tập đánh giá được bảo vệ khi có biến động dữ liệu bất thường. Hệ thống MLOps (T40/T41) chỉ ghi nhận nhật ký, đối soát sai số thực tế và phát cảnh báo `RETRAIN_RECOMMENDED` khi vượt ngưỡng để kỹ sư phê duyệt thủ công.

5. **Hỏi: Kiến trúc cơ sở dữ liệu xử lý chuyển đổi từ SQLite cục bộ sang TiDB Cloud như thế nào?**
   - **Trả lời**: `src/petrotwin/db/tidb.py` cung cấp `TiDBForecastLogStore` triển khai cùng giao diện với SQLite `ForecastLogStore`, dùng SQLAlchemy `QueuePool` + `PyMySQL` với TLS bắt buộc (`ssl.CERT_REQUIRED`, `check_hostname = True`), đọc chung một bộ biến `PETROTWIN_DB_*`, đi kèm migration runner idempotent (`src/petrotwin/db/migrations.py`) cho `001`–`005`.
