@echo off
cd /d C:\apps\packing-3d\redis
"C:\apps\packing-3d\redis\redis-server.exe" redis.conf >> C:\apps\packing-3d\logs\redis.log 2>&1
