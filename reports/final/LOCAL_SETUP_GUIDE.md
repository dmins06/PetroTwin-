# Hướng dẫn Cài đặt & Chạy Cục bộ (Local Setup Guide)

## 1. Yêu cầu môi trường
- **Python**: `3.13.15` (trên host hiện tại: `/usr/bin/python3.13`) khớp với [requirements.json](file:///home/dmin/PetroTwin-/artifacts/models/petrotwin-m4-v1/requirements.json).
- **Node.js (cho Next.js Frontend)**: Node.js `>= 20` và `npm >= 10` *(chưa cài sẵn trên container hiện tại; cần trên máy deploy/dev frontend)*.

## 2. Khởi chạy Backend API (FastAPI)
```bash
cd ~/PetroTwin-
PYTHONPATH=.:src /usr/bin/python3.13 -m uvicorn backend.app.main:app --host 0.0.0.0 --port 8000
```
Kiểm tra sức khỏe:
```bash
curl http://127.0.0.1:8000/health
curl http://127.0.0.1:8000/ready
```

## 3. Khởi chạy Dashboard Streamlit (Cục bộ)
```bash
PETROTWIN_API_URL=http://127.0.0.1:8000 PYTHONPATH=.:src /usr/bin/python3.13 -m streamlit run dashboard/app.py --server.port 8501
```

## 4. Khởi chạy Next.js Frontend (Trên máy có Node.js)
```bash
cd ~/PetroTwin-/frontend
cp .env.example .env.local
# Đặt NEXT_PUBLIC_API_BASE_URL=http://127.0.0.1:8000
npm install
npm run lint && npm run typecheck && npm test && npm run build
npm run dev
```

## 5. Chạy Kiểm thử & Kiểm toán
```bash
PYTHONPATH=.:src /usr/bin/python3.13 -m pytest -q
PYTHONPATH=.:src /usr/bin/python3.13 -m petrotwin.evaluation.independent_reconciliation
PYTHONPATH=.:src /usr/bin/python3.13 -m petrotwin.db.migrations --dry-run
```
