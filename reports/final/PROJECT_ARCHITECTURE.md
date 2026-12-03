# Kiến trúc Hệ thống PetroTwin

## 1. Tổng quan kiến trúc

PetroTwin là hệ thống dự báo giá bán lẻ xăng dầu trong nước Việt Nam theo mô hình hướng sự kiện (event-driven), tách biệt rõ ràng giữa lớp thu thập dữ liệu, lớp mô hình học máy đóng gói bất biến (`petrotwin-m4-v1`), lớp giám sát MLOps (T40–T47), Backend API (FastAPI cho Render), Cơ sở dữ liệu đám mây (TiDB Cloud tương thích MySQL 8.0 + TLS), và Giao diện người dùng chính thức duy nhất (Next.js 15 Trading Terminal cho Vercel; Streamlit `dashboard/` đã ngừng sử dụng).

```mermaid
flowchart LR
    subgraph Sources["Nguồn dữ liệu gốc"]
        EIA["Brent (EIA / FRED)"]
        SBV["USD/VND (Algolab · SBV)"]
        COMECO["Giá bán lẻ VN (COMECO)"]
    end

    subgraph CI["GitHub Actions · Python 3.13"]
        DET["petrotwin-detect.yml"]
        UPD["petrotwin-update.yml\nT14 Runner -> T40 Trigger -> T41 Reconcile"]
    end

    subgraph Storage["TiDB Cloud (Production) / SQLite (Local)"]
        DB[("TiDB Cloud · MySQL 8.0 + TLS\nforecast_log · reconciliation · pipeline_log")]
    end

    subgraph Render["Render · FastAPI Backend (Python 3.13.15)"]
        API["backend/app/main.py\nCORS · X-Request-ID · /health · /ready · /api/v1/*"]
        PKG["artifacts/models/petrotwin-m4-v1\nSARIMAX (Primary) · XGBoost (Backup)\nBOG · TreeSHAP XAI (Q1-Q6)"]
    end

    subgraph Vercel["Vercel · Next.js 15 Frontend"]
        UI["frontend/\n11 Views · NEXT_PUBLIC_API_BASE_URL"]
    end

    EIA --> UPD
    SBV --> UPD
    COMECO --> UPD
    DET -->|repository_dispatch| UPD
    UPD --> DB
    API --> PKG
    API --> DB
    UI -->|HTTPS JSON| API
```

## 2. Thành phần cốt lõi
- **Data Foundation (`src/petrotwin/collectors/`, `src/petrotwin/data/`)**: Thu thập, chuẩn hóa ngày/múi giờ `Asia/Ho_Chi_Minh`, kiểm tra chất lượng, phát hiện trùng lặp và khóa bất biến snapshot `data/processed/`.
- **Forecasting & XAI (`artifacts/models/petrotwin-m4-v1/`, `src/petrotwin/models/`)**:
  - Mô hình chính: `sarimax-t31-tuned-v1` (có fallback minh bạch `naive_persistence` khi `len(group) < min_train_samples`, như trường hợp `gasoline_e10_ron95_iii`).
  - Mô hình dự phòng: `xgboost-t31-tuned-v1`.
  - Quỹ BOG: xác suất `P(SPEND)` (provisional, `calibration_verified = False`) và kịch bản giả định minh họa.
  - XAI: TreeSHAP phi nhân quả + lớp giải thích tự động Q1–Q6 ([T33_Q6_Specification.md](file:///home/dmin/PetroTwin-/docs/T33_Q6_Specification.md)).
- **Database Layer (`src/petrotwin/db/`)**: Kết nối hợp nhất `PETROTWIN_DB_*` sử dụng SQLAlchemy `QueuePool` + `PyMySQL` với TLS `CERT_REQUIRED`, runner migration idempotent `001`–`005`.
- **Backend (`backend/app/`)**: FastAPI hỗ trợ `0.0.0.0:$PORT`, cấu hình `PETROTWIN_CORS_ORIGINS`, structured logging có `X-Request-ID`, graceful shutdown đóng connection pool, không lộ traceback.
- **Frontend (`frontend/`)**: Next.js 15 + TypeScript + Tailwind CSS monochrome trading terminal (11 khu vực chức năng, biểu đồ liên tục Actual/No-BOG/With-BOG, biểu đồ Brent & USD/VND, 100% gọi API thật; Streamlit `dashboard/` đã gỡ bỏ).
