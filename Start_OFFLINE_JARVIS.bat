@echo off
title JARVIS OFFLINE SYSTEM
color 0b

echo ==============================================
echo   JARVIS OFFLINE SYSTEM - INITIALIZING...
echo ==============================================

set "ROOT_DIR=%~dp0"
set "BACKEND_DIR=%ROOT_DIR%JARVIS\JARVIS"

cd /d "%BACKEND_DIR%"

if exist ".venv\Scripts\activate.bat" (
    echo [INFO] Activating virtual environment...
    call ".venv\Scripts\activate.bat"
) else (
    echo [WARNING] Virtual environment not found at %BACKEND_DIR%\.venv
    echo [INFO] Create one with: python -m venv .venv
)

echo [1/2] Launching Local AI Backend (FastAPI - localhost only)...
start "JARVIS-API" /min cmd /c ".venv\Scripts\python.exe -m uvicorn backend.main:app --host 127.0.0.1 --port 8000"

echo [2/2] Launching Voice / CLI Core...
python main.py

pause
