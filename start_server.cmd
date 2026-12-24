@echo off
cd /d "%~dp0server"
if exist "D:\Python312\python.exe" (
  "D:\Python312\python.exe" -u app.py
) else (
  python -u app.py
)
pause
