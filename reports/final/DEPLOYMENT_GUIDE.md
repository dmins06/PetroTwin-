# Hướng dẫn Triển khai Thủ công (Deployment Guide — TiDB Cloud + Render + Vercel)

> **Lưu ý**: Tài liệu này chuẩn bị sẵn cấu hình và lệnh triển khai thủ công; chưa thực hiện deploy production trong phiên local.

## 1. Bước 1 — Khởi tạo TiDB Cloud (Database)
1. Tạo cluster TiDB Cloud Serverless và database `petrotwin`.
2. Tạo user có quyền tối thiểu (least privilege: `SELECT`, `INSERT`, `UPDATE`, `CREATE`, `ALTER`, `INDEX` trên schema `petrotwin.*`; không dùng quyền superuser toàn cluster).
3. Chạy migration idempotent với TLS bắt buộc:
   ```bash
   export PETROTWIN_DB_HOST="<gateway>.tidbcloud.com"
   export PETROTWIN_DB_PORT="4000"
   export PETROTWIN_DB_NAME="petrotwin"
   export PETROTWIN_DB_USER="<user>"
   export PETROTWIN_DB_PASSWORD="<password>"
   export PETROTWIN_DB_SSL="true"
   export PETROTWIN_DB_SSL_CA="/etc/ssl/certs/ca-certificates.crt"

   PYTHONPATH=.:src /usr/bin/python3.13 -m petrotwin.db.migrations --dry-run
   PYTHONPATH=.:src /usr/bin/python3.13 -m petrotwin.db.migrations
   ```
4. Xác minh kết nối sống với TiDB Cloud:
   ```bash
   PETROTWIN_LIVE_TIDB_TEST=1 PYTHONPATH=.:src /usr/bin/python3.13 -m pytest -v tests/unit/test_tidb_database_layer.py -k live_tidb
   ```

## 2. Bước 2 — Triển khai Backend trên Render
Sử dụng Render Blueprint [render.yaml](file:///home/dmin/PetroTwin-/render.yaml):
- **Runtime**: Python `3.13.15` (`PYTHON_VERSION=3.13.15`).
- **Build Command**: `pip install --upgrade pip && pip install -e ".[api,models,mysql]"`.
- **Start Command**: `uvicorn backend.app.main:app --host 0.0.0.0 --port $PORT --timeout-keep-alive 30`.
- **Health Check**: `/health`.
- **Biến môi trường cần nhập trên Render Dashboard**:
  - `PETROTWIN_CORS_ORIGINS=https://<your-vercel-domain>.vercel.app`
  - `PETROTWIN_DB_HOST`, `PETROTWIN_DB_USER`, `PETROTWIN_DB_PASSWORD` (và giữ `PETROTWIN_DB_PORT=4000`, `PETROTWIN_DB_SSL=true`).
- Xác minh sau deploy: `GET https://<render-url>/ready` trả về `HTTP 200` (`ready: true`).

## 3. Bước 3 — Triển khai Frontend trên Vercel
Sử dụng thư mục gốc `frontend/` cùng [vercel.json](file:///home/dmin/PetroTwin-/frontend/vercel.json):
- **Root Directory**: `frontend`
- **Framework**: Next.js (`buildCommand: npm run build`, `outputDirectory: .next`)
- **Environment Variable**: `NEXT_PUBLIC_API_BASE_URL=https://<render-url>` (không bao giờ đưa DB credentials vào Vercel).

## 4. Bước 4 — Cấu hình GitHub Actions Secrets
Cấu hình trong Repository Settings → Secrets and variables → Actions:
- **Variables**: `PETROTWIN_DB_HOST`, `PETROTWIN_DB_PORT` (`4000`), `PETROTWIN_DB_NAME` (`petrotwin`), `PETROTWIN_DB_USER`.
- **Secrets**: `PETROTWIN_DB_PASSWORD`, `PETROTWIN_DISPATCH_TOKEN` (`Contents: Read/Write`, `Actions: Read`).
- Chạy thử thủ công `workflow_dispatch` trên [.github/workflows/petrotwin-update.yml](file:///home/dmin/PetroTwin-/.github/workflows/petrotwin-update.yml) (đã đồng bộ Python `3.13`).
