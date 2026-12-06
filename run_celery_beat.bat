@echo off
setlocal enabledelayedexpansion
cd /d "%~dp0"

echo =======================================================
echo AI Invoice Assistant - Celery Beat Scheduler
echo =======================================================

REM 1. Verify Redis is reachable before launching Celery Beat
if exist "venv\Scripts\python.exe" (
    echo [CHECK] Verifying Redis broker availability...
    "venv\Scripts\python.exe" scripts\check_redis.py
    if !errorlevel! neq 0 (
        echo.
        echo [ERROR] Redis is NOT running or unreachable on 127.0.0.1:6379!
        echo Celery Beat requires an active Redis broker to schedule tasks.
        echo Please start Redis first using run_redis.bat.
        echo.
        pause
        exit /b 1
    )
)

echo.
echo [INFO] Starting Celery Beat Periodic Task Scheduler...
echo.
"%~dp0venv\Scripts\celery.exe" -A ai_invoice_assistant beat --loglevel=info
pause
