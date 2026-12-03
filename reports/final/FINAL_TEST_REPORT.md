# Báo cáo Kiểm thử Tổng hợp Cuối cùng (Final Test Report)

**Ngày thực thi:** 2026-12-03  
**Runtime:** `/usr/bin/python3.13` (`Python 3.13.15`)  
**Branch / HEAD:** `son-branch` / `8dde088` (chưa commit/push/merge)

## 1. Kết quả chạy thực tế sau chỉnh sửa cuối cùng

| Hạng mục kiểm thử | Lệnh thực thi | Kết quả | Trạng thái |
|---|---|---|---|
| **Ruff Lint** | `.venv/bin/ruff check src/petrotwin/db/ backend/app/ dashboard/ src/petrotwin/evaluation/independent_reconciliation.py src/petrotwin/models/explainability/explanation_layer.py src/petrotwin/monitoring/ tests/unit/test_tidb_database_layer.py tests/unit/test_deployment_and_frontend_contract.py ...` | `All checks passed!` (0 lỗi) | `PASS` |
| **Full Pytest Suite** | `PYTHONPATH=.:src /usr/bin/python3.13 -m pytest -q` | **938 passed, 0 failed, 0 errors, 1 skipped** (`176.98s` / `0:02:56`). Test skipped duy nhất: `test_live_tidb_connection_and_roundtrip` (yêu cầu `PETROTWIN_LIVE_TIDB_TEST=1` và credentials TiDB Cloud) | `PASS` |
| **T42 Independent Reconciliation** | `PYTHONPATH=.:src /usr/bin/python3.13 -m petrotwin.evaluation.independent_reconciliation` | `overall_status = "PASS"`, `6.192` dòng OOF, `24/24` pooled, `96/96` per-fold, `156/156` per-product, `6/6` BOG, `8/8` M3/M4 consistency, `max_*_diff = 0.0`, `0` violations | `PASS` |
| **TiDB Migration Dry-Run** | `PYTHONPATH=.:src /usr/bin/python3.13 -m petrotwin.db.migrations --dry-run` | Phát hiện đúng `001`–`005` kèm SHA-256 checksums | `PASS` |
| **Live Local HTTP Smoke (FastAPI + Streamlit)** | `uvicorn backend.app.main:app` + `streamlit run dashboard/app.py --server.headless true` | `/ready=200 (ready=true)`, `X-Request-ID` hiện diện, CORS `https://petrotwin.vercel.app` hoạt động, `POST /api/v1/forecast=200` (4 sản phẩm, `e10_fallback=true`), Streamlit `/_stcore/health=200` | `PASS` |
| **Frontend Static & API Contract Verification** | `tests/unit/test_deployment_and_frontend_contract.py` | `package.json`, `tsconfig.json`, `vercel.json`, `NEXT_PUBLIC_API_BASE_URL`, 11 sections, `used_fallback` + `FallbackBanner` + `StaleDataBanner`, không chứa DB credentials | `PASS` |
| **Next.js `npm install / build / tsc / vitest`** | *(Chưa chạy được tại host này)* | Host không cài đặt `node`/`npm`/`npx` | `BLOCKED (External Toolchain)` |
| **Live TiDB Cloud Integration** | `test_live_tidb_connection_and_roundtrip` | Host không có TiDB Cloud credentials (`PETROTWIN_DB_*`) | `BLOCKED (Credentials)` |
| **Live GitHub Actions Runner** | `.github/workflows/petrotwin-update.yml` | Cần secrets trên GitHub (`PETROTWIN_DB_*`, `PETROTWIN_DISPATCH_TOKEN`) | `BLOCKED (External CI)` |
| **Interactive Browser Visual QA** | *(Chưa chạy được tại host này)* | Host không cài `chromium`/`google-chrome`/`playwright` và chế độ single-agent không gọi browser subagent | `BLOCKED (Browser Tooling)` |
