@echo off
setlocal
cd /d "%~dp0"
where py >nul 2>nul
if errorlevel 1 (
  echo Python Launcher not found. Install Python 3.10+ from python.org and enable Add Python to PATH.
  pause
  exit /b 1
)
py -3 -m venv .venv
if errorlevel 1 goto :fail
call .venv\Scripts\activate.bat
python -m pip install --upgrade pip
pip install -r requirements.txt
if errorlevel 1 goto :fail
if not exist .env (
  python -c "import secrets,pathlib;pathlib.Path('.env').write_text('ADMIN_USER=admin\nADMIN_PASSWORD=VoucherAdmin2026!\nTOKEN_KEY='+secrets.token_urlsafe(48)+'\nTOKEN_TTL_SECONDS=43200\nAPP_TIMEZONE=Asia/Manila\n',encoding='utf-8')"
  echo Created first-run account: admin / VoucherAdmin2026!
  echo CHANGE THIS PASSWORD after first login in the app. Do not share the backend folder.
) else (
  echo Keeping existing .env credentials.
)
echo Install complete. Run run_backend.bat to start the server.
pause
exit /b 0
:fail
echo Backend install failed. Check Python and internet access, then retry.
pause
exit /b 1
