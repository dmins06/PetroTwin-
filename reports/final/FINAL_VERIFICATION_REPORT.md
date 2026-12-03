# PetroTwin — Final Verification & Deployment Readiness Report

**Ngày xác minh:** 2026-12-03  
**Repository:** `dmins06/PetroTwin-` (`/home/dmin/PetroTwin-`)  
**Branch / HEAD:** `son-branch` / `8dde088e86e5f717a55297661a9912a2b634b22a` (**NO COMMIT / NO PUSH / NO MERGE**)  
**Kết luận cuối cùng:** **`READY FOR MANUAL DEPLOYMENT`**

---

## 1. Git Integrity — `PASS`
- **Giải thích minh bạch mâu thuẫn ở báo cáo trước**: Lệnh `git status --porcelain data/ artifacts/ reports/t30/ ...` chỉ kiểm tra các **thư mục được bảo vệ** (và rỗng, chứng minh tài sản bảo vệ không bị chạm vào). Toàn bộ `git status --short --branch` thực tế ghi nhận **25 file tracked đã chỉnh sửa** (`3096 insertions(+), 774 deletions(-)`) và **18 file/thư mục untracked mới** (`frontend/`, `render.yaml`, `src/petrotwin/db/`, `reports/final/`, `reports/m5/`, `database/mysql/005_forecast_monitoring_hardening.sql`, `docs/T33_Q6_Specification.md`, các test mới, các file T42 mới) trên nhánh `son-branch` phía trên commit `8dde088`.
- **Ignore check (`git check-ignore -v`)**: Không có file source code, cấu hình deploy hay tài liệu cần thiết nào bị ignore. Đã bổ sung [frontend/.gitignore](file:///home/dmin/PetroTwin-/frontend/.gitignore) để `frontend/node_modules/` và `frontend/.next/` không làm bẩn `git status`.
- **`git diff --check`**: Sạch (exit code 0, không có lỗi whitespace/conflict).

## 2. Node.js / npm Versions & Security Patch — `PASS`
- **Node.js (Trước → Sau)**: `v22.14.0` (`npm 10.9.2`) → **`v22.23.5` LTS** (`npm 10.9.9`) tại `/home/dmin/.local/node` (đồng bộ `"engines": {"node": "22.x"}` trong `frontend/package.json`; không ảnh hưởng Node hệ thống, `/usr/bin/python3.13` hay `.venv`).
- **Next.js / React / Dependencies (Trước → Sau)**:
  - `next`: `15.2.4` → **`15.5.29`** (không nâng major version; vá toàn bộ CVE nhánh 15.x gồm `CVE-2025-66478`, RCE, SSRF, DoS, cache poisoning và kéo theo vá `sharp`)
  - `eslint-config-next`: `15.2.4` → **`15.5.29`**
  - `react` / `react-dom`: `19.0.0` → **`19.0.9`**
  - `postcss`: `8.5.1` / `next` nested `8.4.31` → **`8.5.34`** (qua `overrides.postcss: "^8.5.23"`, vá 4 advisory High của PostCSS)
  - `vitest` (devDependency): `^3.0.7` → **`5.1.2`** (vá 2 Critical `tinypool` RCE và 2 Moderate `@vitest/mocker`)
- **`npm audit` (Trước → Sau)**:
  - **Trước**: `npm audit` = **6 vulnerabilities (1 moderate, 2 high, 3 critical)**; `npm audit --omit=dev` = **3 vulnerabilities (2 high, 1 critical)**.
  - **Sau**: `npm audit` = **`found 0 vulnerabilities`**; `npm audit --omit=dev` = **`found 0 vulnerabilities`** (không dùng `npm audit fix --force`).

## 3. Frontend Production Build & Monochrome Trading Terminal — `PASS`
- **Giao diện chính thức duy nhất**: Next.js `15.5.29` + React `19.0.9` + Tailwind CSS `3.4.19` Monochrome Trading Terminal (đã gỡ bỏ hoàn toàn Streamlit `dashboard/` và extra `dashboard` trong `pyproject.toml`).
- **Logo chính thức**: Đã tích hợp nguyên bản [frontend/public/petrotwin-logo.jpg](file:///home/dmin/PetroTwin-/frontend/public/petrotwin-logo.jpg) (`34 KB`, SHA-256 `c54a07246539741a53a74cf1ffde2ef523af867ecabab5c8697e538af80b71e7`) vào [TradingSidebar.tsx](file:///home/dmin/PetroTwin-/frontend/src/components/TradingSidebar.tsx) trên nền đen `#000000`.
- **Biểu đồ & Feature Parity**: `PriceChart.tsx` liên tục (Actual + No-BOG + With-BOG có điều kiện + vạch phân tách + bộ chọn khoảng thời gian + hover readout), `MarketCharts.tsx` (Brent USD/bbl & USD/VND), `XaiPanel.tsx` (Q1–Q6 + biểu đồ SHAP + top features), `MonitoringTables.tsx`, form override Brent/FX + `persist_to_log`, và chọn xem bản ghi `forecast_log`.
- **Lệnh**: `cd frontend && npm run lint && npm run typecheck && npm test && npm run build`.
- **Kết quả**: `✔ No ESLint warnings or errors`, `tsc --noEmit` 0 lỗi, Vitest `3 passed (3)`, `next build` thành công (`4/4` static pages).

## 4. TypeScript Strict Check — `PASS`
- Lệnh: `cd frontend && npm run typecheck` (`tsc --noEmit`, `strict: true`).
- Kết quả: **0 lỗi**.

## 5. Lint Result (ESLint + Ruff) — `PASS`
- **Frontend ESLint (`cd frontend && npm run lint`)**: `✔ No ESLint warnings or errors` (đã thêm `frontend/.eslintrc.json`).
- **Backend/Python Ruff (`.venv/bin/ruff check ...`)**: `All checks passed!` (**0 lỗi**).

## 6. Frontend Unit & Browser E2E Tests
- **Vitest Unit Tests (`cd frontend && npm test`)**: **`PASS`** — `vitest v5.1.2`, `3 passed (3)` (`src/lib/api.test.ts`, `1.09s`).
- **Playwright / Chromium Visual QA**: **`BLOCKED`** — Host không cài đặt Chromium/Playwright và chế độ single-agent không gọi browser subagent.

## 7. Backend Regression & BOG Decision Logic Result — `PASS`
- **BOG Decision Logic Fix**: Đã sửa [backend/app/service.py](file:///home/dmin/PetroTwin-/backend/app/service.py) đọc `threshold` từ `self.package.bog_probability.threshold`, dùng quyết định `predicted_spend` của mô hình BOG, và chỉ kích hoạt `scenario_with_bog.available = True` khi `SPEND` + đủ mẫu lịch sử dương. Bổ sung 5 regression test trong [tests/unit/test_bog_decision_logic.py](file:///home/dmin/PetroTwin-/tests/unit/test_bog_decision_logic.py).
- **Runtime**: `/usr/bin/python3.13` (`Python 3.13.15`).
- **Lệnh**: `PYTHONPATH=.:src /usr/bin/python3.13 -m pytest -q`.
- **Kết quả**: **945 passed, 0 failed, 0 errors, 1 skipped** trong `163.26s (0:02:43)`.
- Test duy nhất skipped: `test_live_tidb_connection_and_roundtrip` (`@pytest.mark.skipif` khi chưa có `PETROTWIN_LIVE_TIDB_TEST=1` và credentials TiDB Cloud).

## 8. T42 Independent Reconciliation — `PASS`
- **Lệnh**: `PYTHONPATH=.:src /usr/bin/python3.13 -m petrotwin.evaluation.independent_reconciliation`.
- **Kết quả (`2026-12-03T09:56:27.498018+00:00`)**: `overall_status = "PASS"`, `6.192` dòng OOF, `24/24` pooled, `96/96` per-fold, `156/156` per-product, `6/6` BOG, `8/8` M3/M4 consistency, `max_*_diff = 0.0`, `0` vi phạm cutoff/causality/boundary.

## 9. API Contract Verification (Frontend ↔ FastAPI) — `PASS`
- Đã kiểm tra thực tế toàn bộ JSON keys của 7 GET endpoints và `POST /api/v1/forecast` trên FastAPI, phát hiện và **sửa triệt để 3 lỗi lệch tên trường** trong [types.ts](file:///home/dmin/PetroTwin-/frontend/src/lib/types.ts), [PriceChart.tsx](file:///home/dmin/PetroTwin-/frontend/src/components/PriceChart.tsx) và [PetroTwinWorkspace.tsx](file:///home/dmin/PetroTwin-/frontend/src/components/PetroTwinWorkspace.tsx):
  1. `/api/v1/forecasts/history`: đồng bộ từ `official_prices`/`logged_forecasts`/`retail_price` sang đúng contract backend `official_actuals`/`continuous_forecasts`/`price_value`.
  2. `/api/v1/monitoring/metrics`: đồng bộ sang đúng cấu trúc lồng `live_monitoring`, `freshness`, `independent_audit_t42.summary`.
  3. `/status`: đồng bộ từ `log_summary`/`retrain_gate` sang đúng contract backend `forecast_log_summary`/`retrain_policy`.
- Giữ nguyên nguyên tắc: SHAP phi nhân quả, không tạo dữ liệu giả, hiển thị rõ `used_fallback` + `fallback_reason` (`gasoline_e10_ron95_iii`), và cảnh báo `StaleDataBanner`.

## 10. Vercel Configuration — `PASS`
- [frontend/vercel.json](file:///home/dmin/PetroTwin-/frontend/vercel.json) (`framework: nextjs`, `buildCommand: npm run build`, `outputDirectory: .next`), [frontend/.env.example](file:///home/dmin/PetroTwin-/frontend/.env.example) (`NEXT_PUBLIC_API_BASE_URL`), zero DB credentials trong frontend.

## 11. Render Configuration — `PASS`
- [render.yaml](file:///home/dmin/PetroTwin-/render.yaml): `PYTHON_VERSION=3.13.15`, `uvicorn backend.app.main:app --host 0.0.0.0 --port $PORT --timeout-keep-alive 30`, `healthCheckPath: /health`, `PETROTWIN_CORS_ORIGINS`, `PETROTWIN_DB_*`, graceful shutdown + `X-Request-ID` + safe HTTP 500 JSON giữ nguyên CORS header.

## 12. TiDB Cloud Configuration
- **Driver, TLS, Pooling, Unit Tests & Migration Dry-Run**: **`PASS`** (`PyMySQL` + SQLAlchemy `QueuePool`, `ssl.CERT_REQUIRED`, `check_hostname=True`, `pool_pre_ping=True`, `petrotwin.db.migrations --dry-run` phát hiện đủ `001`–`005` kèm SHA-256).
- **Live TiDB Cloud Connection & Migration**: **`BLOCKED`** (chưa có credentials TiDB Cloud tại máy local; không dùng SQLite để giả lập TiDB PASS).

## 13. Protected Asset Integrity — `PASS`
- `data/`, `artifacts/models/petrotwin-m4-v1/`, `reports/t30/`, `reports/t31/`, `reports/t32/`, `reports/t32b/`, `reports/t34/`, `reports/t35/` nguyên vẹn 100%; `auto_retrain_on_new_data: false` được giữ nguyên.

## 14. Các giới hạn chưa thể xác minh (`BLOCKED`)
1. **Live TiDB Cloud** (kết nối TLS & chạy migration `001`–`005` trên cluster thật): cần credentials `PETROTWIN_DB_*`.
2. **Live GitHub Actions CI**: cần cấu hình secrets/vars (`PETROTWIN_DB_*`, `PETROTWIN_DISPATCH_TOKEN`) trên GitHub repository.
3. **Browser Visual QA (Playwright/Chromium)**: host không có Chromium/Playwright.

## 15. Hướng dẫn triển khai thủ công tiếp theo
Xem chi tiết từng lệnh trong [DEPLOYMENT_GUIDE.md](file:///home/dmin/PetroTwin-/reports/final/DEPLOYMENT_GUIDE.md):
1. Review `git status` / `git diff`, commit và push lên `son-branch`.
2. Chạy `PYTHONPATH=.:src /usr/bin/python3.13 -m petrotwin.db.migrations` và `PETROTWIN_LIVE_TIDB_TEST=1 pytest -v tests/unit/test_tidb_database_layer.py -k live_tidb` với credentials TiDB Cloud.
3. Deploy Backend lên Render từ `render.yaml` và xác minh `GET /ready` trả `200`.
4. Deploy Frontend `frontend/` lên Vercel với `NEXT_PUBLIC_API_BASE_URL=https://<render-url>` và kiểm tra trực quan trên trình duyệt.
