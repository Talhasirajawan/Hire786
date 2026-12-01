@echo off
cd /d "%~dp0"

set "PY=python"
if exist ".venv\Scripts\python.exe" set "PY=.venv\Scripts\python.exe"

rem Merge the jobs the cloud run fetched (sync.url in config.yaml). Skipped when offline or not set up.
"%PY%" main.py sync
"%PY%" main.py serve

pause
