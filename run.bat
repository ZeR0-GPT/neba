@echo off
cd /d "%~dp0"
if not exist .venv py -m venv .venv || python -m venv .venv
.venv\Scripts\python -m pip install -q -r requirements.txt || (pause & exit /b 1)
if not exist .env copy .env.example .env
.venv\Scripts\python run.py
pause
