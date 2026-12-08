#!/usr/bin/env bash
# Start API, workers and UI (Linux/macOS). Logs go to var/.
set -euo pipefail
source .venv/bin/activate
mkdir -p var
nohup uvicorn backend.main:app --host 127.0.0.1 --port 8000 > var/api.log 2>&1 &
nohup python -m backend.workers.run_workers > var/workers.log 2>&1 &
nohup streamlit run frontend/app.py --server.address 127.0.0.1 > var/streamlit.log 2>&1 &
echo "Open http://127.0.0.1:8501  (API docs: http://127.0.0.1:8000/docs)"
