# Windows setup (PowerShell). Run from the repository folder.
$ErrorActionPreference = "Stop"
conda create -n freight-ai python=3.12 -y
conda activate freight-ai
python -m pip install --upgrade pip
pip install -r requirements.txt
if (-not (Test-Path .env)) { Copy-Item .env.example .env; Write-Host "Edit .env: SOURCE_DATA_DIR, TOKEN_VAULT_KEY, SESSION_SECRET, PSEUDONYM_SECRET" }
docker compose up -d          # PostgreSQL + pgvector
Start-Sleep -Seconds 8
alembic upgrade head
python scripts/create_admin.py
Write-Host "Tesseract OCR must be installed and on PATH (https://github.com/UB-Mannheim/tesseract/wiki)."
Write-Host "Then: python -m tools.ocr_all ; python -m tools.ingest_documents ; python -m tools.build_index"
