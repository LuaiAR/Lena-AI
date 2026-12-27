@echo off
cd /d "%~dp0backend"
".venv\Scripts\python.exe" -B -m agent.owner
if errorlevel 1 pause
