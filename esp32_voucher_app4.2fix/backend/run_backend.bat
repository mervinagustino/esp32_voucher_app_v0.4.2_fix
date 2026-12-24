@echo off
setlocal
cd /d "%~dp0"
if not exist .venv\Scripts\python.exe (
  echo Run install_backend.bat first.
  pause
  exit /b 1
)
if not exist .env (
  echo .env missing. Run install_backend.bat first.
  pause
  exit /b 1
)
call .venv\Scripts\activate.bat
python -m uvicorn main:app --host 0.0.0.0 --port 8080 --env-file .env
pause
