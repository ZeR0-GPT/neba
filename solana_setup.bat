@echo off
cd /d "%~dp0"
if not exist .venv\Scripts\python.exe (
  echo Run run.bat once first.
  pause
  exit /b 1
)
.venv\Scripts\python.exe -m pip install -q -r requirements.txt
.venv\Scripts\python.exe solana_setup.py
pause
