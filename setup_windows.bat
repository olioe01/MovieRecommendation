@echo off
REM Egyszeri telepítés Windows alatt (Python 3.10+ szükséges)
cd /d %~dp0
py -3 -m venv .venv || python -m venv .venv
call .venv\Scripts\activate.bat
python -m pip install --upgrade pip
pip install torch --index-url https://download.pytorch.org/whl/cpu
pip install -r requirements.txt
if not exist .env copy .env.example .env
echo.
echo Kesz! Ird be a TMDB kulcsot a .env fajlba, majd inditsd: run_windows.bat
pause
