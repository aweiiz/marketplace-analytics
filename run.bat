@echo off
cd /d "%~dp0"
if not exist .venv\Scripts\python.exe python -m venv .venv
.venv\Scripts\python -m pip install -q --disable-pip-version-check -r requirements.txt
start "" http://127.0.0.1:8000
.venv\Scripts\python -m uvicorn app.main:app --port 8000
