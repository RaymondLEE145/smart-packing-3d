@echo off
cd /d C:\apps\packing-3d\backend
set PYTHONUNBUFFERED=1
set PYTHONIOENCODING=utf-8
"C:\apps\packing-3d\.venv\Scripts\python.exe" -m uvicorn app.main:app --host 127.0.0.1 --port 8000 >> C:\apps\packing-3d\logs\api.log 2>&1
