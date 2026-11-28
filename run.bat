@echo off
chcp 65001 >nul
cd /d "%~dp0"
if exist .venv\Scripts\activate.bat call .venv\Scripts\activate.bat
set PORT=%1
if "%PORT%"=="" set PORT=8000
echo myAISky 서버 시작: http://127.0.0.1:%PORT%
start "" /min cmd /c "timeout /t 3 /nobreak >nul & start http://127.0.0.1:%PORT%"
python -m uvicorn backend.main:app --reload --port %PORT%
pause
