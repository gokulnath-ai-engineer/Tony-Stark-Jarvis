@echo off
title JARVIS CORE SYSTEM
color 0a

echo ==============================================
echo   INITIALIZING JARVIS FULL STACK...
echo ==============================================

set "ROOT_DIR=%~dp0"
set "BACKEND_DIR=%ROOT_DIR%JARVIS\JARVIS"
set "FRONTEND_DIR=%ROOT_DIR%frountend"

if not exist "%BACKEND_DIR%\.venv\Scripts\python.exe" (
    echo [ERROR] Python virtual environment not found at:
    echo         %BACKEND_DIR%\.venv
    echo [INFO]  Create it with:
    echo         cd /d "%BACKEND_DIR%" ^&^& python -m venv .venv ^&^& .venv\Scripts\pip install -r requirements.txt
    pause
    exit /b 1
)

if exist "%BACKEND_DIR%\.env" (
    echo [INFO] Loaded backend .env
) else if exist "%ROOT_DIR%\.env" (
    echo [INFO] Loaded root .env
) else (
    echo [INFO] No .env found - using SQLite + local Ollama defaults.
)

echo [1/2] Starting JARVIS Backend on http://0.0.0.0:8000 ...
start "JARVIS Backend (8000)" cmd /k "cd /d ""%BACKEND_DIR%"" && .venv\Scripts\python.exe -m uvicorn backend.main:app --host 0.0.0.0 --port 8000"

if exist "%FRONTEND_DIR%\package.json" (
    if not exist "%FRONTEND_DIR%\node_modules" (
        echo [INFO] Installing frontend dependencies...
        pushd "%FRONTEND_DIR%"
        call npm.cmd install
        popd
    )
    echo [2/2] Starting JARVIS Frontend on http://localhost:5173 ...
    start "JARVIS Frontend (5173)" cmd /k "cd /d ""%FRONTEND_DIR%"" && npm.cmd run dev"
) else (
    echo [WARNING] Frontend folder not found at %FRONTEND_DIR%
)

echo.
echo [READY] Backend:  http://localhost:8000/docs
echo [READY] Frontend: http://localhost:5173
echo.
pause
