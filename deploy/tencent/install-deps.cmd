@echo off
cd /d C:\apps\packing-3d
"C:\apps\packing-3d\.venv\Scripts\python.exe" -m pip install --no-cache-dir --timeout 45 --retries 3 -i https://mirrors.aliyun.com/pypi/simple/ --trusted-host mirrors.aliyun.com -r C:\apps\packing-3d\requirements.txt > C:\apps\packing-3d\logs\pip-out.log 2>&1
echo EXIT=%ERRORLEVEL% >> C:\apps\packing-3d\logs\pip-out.log
