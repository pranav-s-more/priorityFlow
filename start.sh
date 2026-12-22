#!/usr/bin/env bash
set -euo pipefail
cd "$(dirname "$0")"
command -v python3 >/dev/null || { echo "Python 3.10+ is required"; exit 1; }
command -v node >/dev/null || { echo "Node.js 18+ is required"; exit 1; }
command -v npm >/dev/null || { echo "npm is required"; exit 1; }
python3 -m venv backend/.venv
source backend/.venv/bin/activate
python -m pip install -r backend/requirements.txt
cd frontend
npm install
cd ..
python -c "from backend.app.storage.service import StorageService; StorageService('data')"
python -m uvicorn app.main:app --app-dir backend --host 127.0.0.1 --port 8000 &
API_PID=$!
cd frontend
npm run dev -- --host 127.0.0.1 &
UI_PID=$!
trap 'kill "$API_PID" "$UI_PID" 2>/dev/null || true' EXIT INT TERM
echo "PriorityFlow UI: http://localhost:5173 | API: http://localhost:8000"
wait
