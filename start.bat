@echo off
chcp 65001 >nul
cd /d "%~dp0"

if not exist ".venv\Scripts\python.exe" (
  echo Creating virtual environment...
  python -m venv .venv
  .venv\Scripts\pip.exe install -r requirements.txt
)

echo Starting uKit / RuSender Support Assistant at http://127.0.0.1:8000
start "" cmd /c "timeout /t 2 >nul && start http://127.0.0.1:8000"
.venv\Scripts\python.exe -m uvicorn app.main:app --host 127.0.0.1 --port 8000
