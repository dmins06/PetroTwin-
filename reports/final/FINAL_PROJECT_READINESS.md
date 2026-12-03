# PetroTwin — Final Project Readiness Handover

**Ngày hoàn tất:** 2026-12-03  
**Repository:** `dmins06/PetroTwin-` (`/home/dmin/PetroTwin-`)  
**Branch / HEAD:** `son-branch` / `8dde088` (**NO COMMIT / NO PUSH / NO MERGE**)  
**Protected Assets:** `data/`, `artifacts/models/petrotwin-m4-v1/`, `reports/t30/`–`reports/t32b/`, `reports/t34/`, `reports/t35/` — **100% UNCHANGED**  
**Retrain Policy:** `auto_retrain_on_new_data: false` — **PRESERVED**

---

### 1. Project completion
- **Đã hoàn thành**: Toàn bộ lớp TiDB Cloud + TLS + migration runner (`src/petrotwin/db/`), chuẩn hóa FastAPI backend cho Render (`backend/app/`, `render.yaml`), ứng dụng Next.js 15 cho Vercel (`frontend/`, 11 khu vực), đồng bộ CI Python `3.13` (`.github/workflows/petrotwin-update.yml`), sửa rò rỉ env trong `tests/unit/test_runner.py`, và hoàn thiện toàn bộ bộ tài liệu tiếng Việt `reports/final/*.md`.
- **Hạn chế trung thực**: `gasoline_e10_ron95_iii` sử dụng `naive_persistence` fallback (`insufficient_history`) do lịch sử dữ liệu trước 2026 ngắn; BOG ở trạng thái provisional (`calibration_verified = False`); TreeSHAP bị khóa cho kỳ `>= 2026` (`final_test_locked = True`).

### 2. Backend readiness
- **FastAPI (`backend/app/main.py`, `schemas.py`, `service.py`)**: `PASS`
- **Endpoints**: `/health`, `/ready` (model package + DB `ping()`), `/status`, `/api/v1/products` (4 default products), `/api/v1/forecast` (có `used_fallback`, `fallback_reason`, BOG, XAI Q1–Q6), `/api/v1/forecasts/history`, `/api/v1/monitoring/metrics`, `/api/v1/monitoring/reconcile`, `/api/v1/monitoring/reconciliation/history`.
- **Runtime**: Đã xác minh trên `/usr/bin/python3.13` (`Python 3.13.15`) khớp `petrotwin-m4-v1/requirements.json`.
- **Production hardening**: Bind `0.0.0.0:$PORT`, `PETROTWIN_CORS_ORIGINS`, `X-Request-ID`, structured JSON logging không lộ secret, HTTP 500 JSON an toàn không lộ traceback và vẫn giữ header CORS, graceful shutdown đóng DB pool.

### 3. Database readiness
- **TiDB Compatibility & Driver**: `PASS` — `PyMySQL` + SQLAlchemy `QueuePool` (`src/petrotwin/db/tidb.py`), dùng chung bộ biến `PETROTWIN_DB_*` (+ fallback `DATABASE_URL`).
- **TLS**: `PASS` — `ssl.create_default_context` với `verify_mode = ssl.CERT_REQUIRED` và `check_hostname = True`.
- **Migrations**: `PASS (Local/Dry-Run)` — `src/petrotwin/db/migrations.py` hỗ trợ `schema_migrations`, checksum SHA-256, và xử lý idempotent cho migration `005` trên MySQL 8.0 / TiDB Cloud.
- **Integration Tests**: `5 passed, 1 skipped` (`test_tidb_database_layer.py`).
- **Chưa xác minh live**: Kết nối TiDB Cloud thực tế và chạy migration trên cluster thật (`BLOCKED` do thiếu credentials TiDB Cloud tại máy local).

### 4. Frontend readiness
- **Framework**: Next.js 15.5.29 + React 19.0.9 + TypeScript strict + Tailwind CSS monochrome trading terminal trong `frontend/` — **giao diện người dùng chính thức duy nhất** (Streamlit `dashboard/` đã được gỡ bỏ hoàn toàn khỏi codebase và `pyproject.toml`).
- **11 khu vực chức năng**: Overview, Forecast, Product Comparison, Historical Prices, Model Performance, BOG, XAI (Q1–Q6), Data Quality, Monitoring, Reconciliation, System Health.
- **API Integration**: 100% gọi backend qua `NEXT_PUBLIC_API_BASE_URL`, zero mock data, zero DB credentials, hiển thị `FallbackBanner`, `StaleDataBanner`, loading/empty/error states. Đã đối chiếu trực tiếp với FastAPI thực tế và sửa 3 điểm lệch tên trường (`official_actuals`/`continuous_forecasts`/`price_value`, `live_monitoring`/`freshness`/`independent_audit_t42`, `forecast_log_summary`/`retrain_policy`).
- **Build, Security & Checks (Node.js `v22.23.5` LTS, npm `10.9.9`)**: **`PASS`** — `next@15.5.29`, `react@19.0.9`, `postcss@8.5.34`, `vitest@5.1.2`; `npm audit` và `npm audit --omit=dev` = **`0 vulnerabilities`** (giảm từ 6 vulnerabilities gồm 3 critical, 2 high, 1 moderate); `npm ci` PASS, `npm run lint` (`0` lỗi), `npm run typecheck` (`0` lỗi), `npm test` (`3/3` Vitest passed), `npm run build` (`✓ Compiled successfully`, `4/4` static pages, `112 kB`), live `next start` HTTP `200`.
- **Chưa xác minh cục bộ**: Visual QA bằng trình duyệt thực tế (`BLOCKED` vì host chưa cài Chromium/Playwright).

### 5. Testing
- **Full Pytest (`/usr/bin/python3.13`)**: **945 passed, 0 failed, 0 errors, 1 skipped** (`163.26s`).
- **Ruff (`.venv/bin/ruff`)**: **0 errors (`All checks passed!`)**.
- **T42 Independent Reconciliation**: **PASS** (`6.192` OOF rows, `0.0` max diff, `0` violations).
- **Frontend (`Node v22.23.5`, `next@15.5.29`, Logo tích hợp)**: **PASS** (`npm audit` = `0 vulnerabilities`, `next lint` 0 lỗi, `tsc --noEmit` 0 lỗi, `vitest run` 3/3 passed, `next build` thành công, `next start` HTTP 200 cho `/` và `/petrotwin-logo.jpg`).
- **Backend & Local E2E HTTP Smoke**: **PASS** (`uvicorn` + `next start` trả `200 OK`, BOG `NO_SPEND` tắt Kịch bản 2 đúng nghiệp vụ).

### 6. Deployment readiness
- **Render**: [render.yaml](file:///home/dmin/PetroTwin-/render.yaml) (`PYTHON_VERSION=3.13.15`, `0.0.0.0:$PORT`, `/health`, env vars).
- **Vercel**: [frontend/vercel.json](file:///home/dmin/PetroTwin-/frontend/vercel.json), [frontend/.env.example](file:///home/dmin/PetroTwin-/frontend/.env.example).
- **TiDB Cloud**: [DATABASE_DESIGN.md](file:///home/dmin/PetroTwin-/reports/final/DATABASE_DESIGN.md) và [DEPLOYMENT_GUIDE.md](file:///home/dmin/PetroTwin-/reports/final/DEPLOYMENT_GUIDE.md).
- **Lệnh chạy sau khi cấp credentials / trên máy deploy**:
  1. TiDB migrations: `PYTHONPATH=.:src /usr/bin/python3.13 -m petrotwin.db.migrations`
  2. Live TiDB test: `PETROTWIN_LIVE_TIDB_TEST=1 PYTHONPATH=.:src /usr/bin/python3.13 -m pytest -v tests/unit/test_tidb_database_layer.py -k live_tidb`
  3. Frontend verify (trên máy có Node >= 20): `cd frontend && npm install && npm run lint && npm run typecheck && npm test && npm run build`

### 7. Remaining blockers
- **Code blocker**: **KHÔNG CÒN (0)**.
- **Infrastructure / Browser blocker**: Host local không cài `chromium`/`playwright` (chưa chạy được browser visual QA / screenshots tại máy này).
- **Credentials blocker**: Chưa có credentials TiDB Cloud (`PETROTWIN_DB_*`) để chạy `test_live_tidb_connection_and_roundtrip` và migration thật.
- **External verification blocker**: Chưa chạy live GitHub Actions workflow với `PETROTWIN_DB_*` và `PETROTWIN_DISPATCH_TOKEN`.

Xem báo cáo xác minh chi tiết đầy đủ tại [FINAL_VERIFICATION_REPORT.md](file:///home/dmin/PetroTwin-/reports/final/FINAL_VERIFICATION_REPORT.md).

### 8. Final decision

`READY FOR MANUAL DEPLOYMENT`
