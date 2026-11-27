@echo off
cd /d %~dp0
powershell -NoProfile -ExecutionPolicy Bypass -File "%~dp0update.ps1"
start "" /b powershell -NoProfile -WindowStyle Hidden -Command "Start-Sleep -Seconds 6; Start-Process http://localhost:8501"
.venv\Scripts\python.exe -m streamlit run app.py --server.port 8501
