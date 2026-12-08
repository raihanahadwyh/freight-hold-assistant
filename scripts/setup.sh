#!/usr/bin/env bash
# Linux/macOS setup. Requires Python 3.12, Docker (or a local PostgreSQL 16 with pgvector), Tesseract.
set -euo pipefail
python3.12 -m venv .venv && source .venv/bin/activate
pip install --upgrade pip && pip install -r requirements.txt
[ -f .env ] || { cp .env.example .env; echo "Edit .env (SOURCE_DATA_DIR, TOKEN_VAULT_KEY, SESSION_SECRET, PSEUDONYM_SECRET)"; }
docker compose up -d && sleep 8
alembic upgrade head
python scripts/create_admin.py
echo "Next: python -m tools.ocr_all && python -m tools.ingest_documents && python -m tools.build_index"
