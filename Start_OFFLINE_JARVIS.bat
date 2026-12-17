@echo off
title JARVIS OFFLINE SYSTEM
color 0b

echo ==============================================
echo   JARVIS OFFLINE WORKER & LISTENING SYSTEM
echo ==============================================

set "ROOT_DIR=%~dp0"
set "BACKEND_DIR=%ROOT_DIR%JARVIS\JARVIS"
set "FRONTEND_DIR=%ROOT_DIR%frountend"
set "JARVIS_OFFLINE=1"

if not exist "%BACKEND_DIR%\.venv\Scripts\python.exe" (
    echo [ERROR] Virtual environment not found at %BACKEND_DIR%\.venv
    pause
    exit /b 1
)

echo [1/3] Launching Local Offline AI Backend (127.0.0.1:8000, Ollama + SQLite)...
start "JARVIS-OFFLINE-API" /min cmd /k "cd /d ""%BACKEND_DIR%"" && set JARVIS_OFFLINE=1 && .venv\Scripts\python.exe -m uvicorn backend.main:app --host 127.0.0.1 --port 8000"

if exist "%FRONTEND_DIR%\package.json" (
    echo [2/3] Launching Red & Blue JARVIS HUD (http://localhost:5173)...
    start "JARVIS-HUD" /min cmd /c "cd /d ""%FRONTEND_DIR%"" && npm.cmd run dev"
    timeout /t 3 /nobreak >nul
    start "" "http://localhost:5173"
)

echo [3/3] Launching Offline "Hey Dude" Voice Wake Daemon...
cd /d "%BACKEND_DIR%"
.venv\Scripts\python.exe main.py --wake

pause
