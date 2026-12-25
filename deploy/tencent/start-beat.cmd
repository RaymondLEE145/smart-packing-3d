@echo off
cd /d C:\apps\packing-3d\backend
set PYTHONUNBUFFERED=1
set PYTHONIOENCODING=utf-8
"C:\apps\packing-3d\.venv\Scripts\python.exe" -m celery -A app.celery_app:celery_app beat --loglevel=INFO -s C:\apps\packing-3d\data\celerybeat-schedule >> C:\apps\packing-3d\logs\beat.log 2>&1
