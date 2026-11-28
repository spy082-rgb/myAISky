@echo off
chcp 65001 >nul
cd /d "%~dp0"
if exist .venv\Scripts\activate.bat call .venv\Scripts\activate.bat
echo myAISky 서버 시작: http://127.0.0.1:8000
python -m uvicorn backend.main:app --reload
pause
