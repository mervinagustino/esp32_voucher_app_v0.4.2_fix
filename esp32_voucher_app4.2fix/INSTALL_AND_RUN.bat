@echo off
setlocal
cd /d "%~dp0"
call backend\install_backend.bat
if errorlevel 1 exit /b 1
call backend\run_backend.bat
