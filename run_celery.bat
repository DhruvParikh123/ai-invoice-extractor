@echo off
setlocal enabledelayedexpansion
cd /d "%~dp0"

echo =======================================================
echo AI Invoice Assistant - Celery Worker Launcher
echo =======================================================

REM 1. Verify Redis is reachable before launching Celery worker
if exist "venv\Scripts\python.exe" (
    echo [CHECK] Verifying Redis broker availability...
    "venv\Scripts\python.exe" scripts\check_redis.py
    if !errorlevel! neq 0 (
        echo.
        echo [ERROR] Redis is NOT running or unreachable on 127.0.0.1:6379!
        echo The Celery worker cannot start without an active Redis broker.
        echo Please start Redis first using run_redis.bat or scripts\start_all_services.bat.
        echo.
        pause
        exit /b 1
    )
)

echo.
echo [INFO] Redis broker is verified online.
echo [INFO] Starting Windows-compatible Celery Worker (pool=solo)...
echo.
"%~dp0venv\Scripts\celery.exe" -A ai_invoice_assistant worker --loglevel=info -P solo
pause
