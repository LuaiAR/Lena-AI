@echo off
setlocal
cd /d "%~dp0" || exit /b 1
if not exist "backend\.venv\Scripts\python.exe" (
  echo Missing Python environment. Follow README.md setup first.
  pause
  exit /b 1
)
set "PYTHONUTF8=1"
if /i "%~1"=="check" (
  "backend\.venv\Scripts\python.exe" -B scripts\doctor.py
  exit /b
)
"backend\.venv\Scripts\python.exe" scripts\supervise.py --desktop
if errorlevel 1 (
  echo Startup failed. Check data\logs\supervisor.log.
  pause
  exit /b 1
)
