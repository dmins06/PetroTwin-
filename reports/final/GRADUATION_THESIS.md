# Báo cáo Tổng hợp Đồ án Tốt nghiệp — PetroTwin

## 1. Đặt vấn đề & Mục tiêu
Xây dựng hệ thống dự báo giá bán lẻ xăng dầu trong nước Việt Nam (**PetroTwin**) cho 4 mặt hàng trọng tâm (`gasoline_e10_ron95_iii`, `gasoline_e5_ron92_ii`, `diesel_0001s_v`, `diesel_005s_ii`) dựa trên dữ liệu thị trường năng lượng quốc tế (Brent EIA/FRED), tỷ giá trung tâm USD/VND (Algolab · SBV) và chuỗi giá điều hành trong nước (COMECO), kết hợp mô phỏng kịch bản Quỹ Bình ổn giá (BOG), giải thích mô hình XAI (Q1–Q6) và quy trình vận hành MLOps đầy đủ (T40–T47).

## 2. Đóng góp kỹ thuật chính
1. **Đường ống dữ liệu chuẩn hóa & chống rò rỉ**: Xem [DATA_PIPELINE.md](file:///home/dmin/PetroTwin-/reports/final/DATA_PIPELINE.md).
2. **Hệ thống mô hình & XAI minh bạch**: SARIMAX tuned (Primary), XGBoost tuned (Backup), cơ chế fallback minh bạch cho E10 (`insufficient_history`), kịch bản BOG giả định tách bạch dữ liệu quan sát, và giải thích tự động 6 nhóm câu hỏi Q1–Q6 (với Q6 bổ sung `DONE_WITH_SUPPLEMENTARY_Q6`). Xem [MODEL_METHODOLOGY.md](file:///home/dmin/PetroTwin-/reports/final/MODEL_METHODOLOGY.md) và [MODEL_EVALUATION.md](file:///home/dmin/PetroTwin-/reports/final/MODEL_EVALUATION.md).
3. **Kiến trúc MLOps & Kiểm toán độc lập (T40–T47)**: Trigger theo thay đổi dữ liệu có fingerprint chống trùng lặp, khóa tệp, đối soát giá thực tế nhân quả bất biến, và kiểm toán độc lập T42 đạt `0.0` sai lệch trên `6.192` dòng OOF. Xem [MLOPS_ARCHITECTURE.md](file:///home/dmin/PetroTwin-/reports/final/MLOPS_ARCHITECTURE.md).
4. **Sẵn sàng kiến trúc triển khai đám mây (Render + Vercel + TiDB Cloud)**:
   - TiDB Cloud (`src/petrotwin/db/tidb.py`, `migrations.py`): TLS `CERT_REQUIRED`, `QueuePool`, migration idempotent `001`–`005` ([DATABASE_DESIGN.md](file:///home/dmin/PetroTwin-/reports/final/DATABASE_DESIGN.md)).
   - FastAPI Backend (`backend/app/`, `render.yaml`): CORS theo env, `X-Request-ID`, graceful shutdown, không lộ traceback ([API_DOCUMENTATION.md](file:///home/dmin/PetroTwin-/reports/final/API_DOCUMENTATION.md)).
   - Next.js 15 Frontend (`frontend/`, `vercel.json`): 11 khu vực chức năng gọi 100% API thật, responsive desktop/mobile, giữ nguyên Streamlit (`dashboard/app.py`) cho vận hành cục bộ.

## 3. Tài liệu chi tiết kèm theo
- [PROJECT_ARCHITECTURE.md](file:///home/dmin/PetroTwin-/reports/final/PROJECT_ARCHITECTURE.md)
- [LOCAL_SETUP_GUIDE.md](file:///home/dmin/PetroTwin-/reports/final/LOCAL_SETUP_GUIDE.md)
- [DEPLOYMENT_GUIDE.md](file:///home/dmin/PetroTwin-/reports/final/DEPLOYMENT_GUIDE.md)
- [DEMO_SCRIPT.md](file:///home/dmin/PetroTwin-/reports/final/DEMO_SCRIPT.md)
- [DEFENSE_QA.md](file:///home/dmin/PetroTwin-/reports/final/DEFENSE_QA.md)
- [REPRODUCIBILITY_GUIDE.md](file:///home/dmin/PetroTwin-/reports/final/REPRODUCIBILITY_GUIDE.md)
- [FINAL_TEST_REPORT.md](file:///home/dmin/PetroTwin-/reports/final/FINAL_TEST_REPORT.md)
- [PROJECT_COMPLETION_REPORT.md](file:///home/dmin/PetroTwin-/reports/final/PROJECT_COMPLETION_REPORT.md)
- [FINAL_PROJECT_READINESS.md](file:///home/dmin/PetroTwin-/reports/final/FINAL_PROJECT_READINESS.md)
