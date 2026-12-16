@echo off
title JARVIS BACKGROUND DAEMON
set "ROOT_DIR=%~dp0"
set "BACKEND_DIR=%ROOT_DIR%JARVIS\JARVIS"
set "PY=%BACKEND_DIR%\.venv\Scripts\python.exe"

if not exist "%PY%" (
    exit /b 1
)

cd /d "%BACKEND_DIR%"

:: Start Backend API + Mobile HUD server silently
start "JARVIS-API-Daemon" /min "%PY%" -m uvicorn backend.main:app --host 0.0.0.0 --port 8000

:: Start Always-On "Hey Dude" Wake Word Voice Daemon
start "JARVIS-Voice-Daemon" /min "%PY%" main.py --wake
