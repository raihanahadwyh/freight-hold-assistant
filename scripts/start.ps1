# Start API, workers and UI in separate windows (Windows).
Start-Process powershell -ArgumentList "-NoExit","-Command","conda activate freight-ai; uvicorn backend.main:app --host 127.0.0.1 --port 8000"
Start-Process powershell -ArgumentList "-NoExit","-Command","conda activate freight-ai; python -m backend.workers.run_workers"
Start-Process powershell -ArgumentList "-NoExit","-Command","conda activate freight-ai; streamlit run frontend/app.py"
Write-Host "Open http://127.0.0.1:8501 (API docs: http://127.0.0.1:8000/docs)"
