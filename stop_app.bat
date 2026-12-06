@echo off
setlocal enabledelayedexpansion
cd /d "%~dp0"

:: ============================================================
::  AI Invoice Assistant - Graceful Service Stop Script
::  Stops ONLY the windows started by start_app.bat:
::    - Django (AIA)
::    - Celery Worker (AIA)
::    - Celery Beat (AIA)
::    - Redis Server (AIA)  [only if started by start_app.bat]
::
::  Does NOT touch any other Redis or Celery processes.
:: ============================================================

echo.
echo  ============================================================
echo   AI Invoice Assistant - Stopping Services
echo  ============================================================
echo.

:: ?? Stop Django ?????????????????????????????????????????????
echo [1/4] Stopping Django (AIA) window...
tasklist /FI "WINDOWTITLE eq Django (AIA)" 2>nul | find "cmd.exe" >nul 2>&1
if !errorlevel! equ 0 (
    taskkill /FI "WINDOWTITLE eq Django (AIA)" /F >nul 2>&1
    echo  [OK] Django window closed.
) else (
    echo  [--] Django window was not running.
)

:: ?? Stop Celery Beat ????????????????????????????????????????
echo.
echo [2/4] Stopping Celery Beat (AIA) window...
tasklist /FI "WINDOWTITLE eq Celery Beat (AIA)" 2>nul | find "cmd.exe" >nul 2>&1
if !errorlevel! equ 0 (
    taskkill /FI "WINDOWTITLE eq Celery Beat (AIA)" /F >nul 2>&1
    echo  [OK] Celery Beat window closed.
) else (
    echo  [--] Celery Beat window was not running.
)

:: ?? Stop Celery Worker ??????????????????????????????????????
echo.
echo [3/4] Stopping Celery Worker (AIA) window...
tasklist /FI "WINDOWTITLE eq Celery Worker (AIA)" 2>nul | find "cmd.exe" >nul 2>&1
if !errorlevel! equ 0 (
    taskkill /FI "WINDOWTITLE eq Celery Worker (AIA)" /F >nul 2>&1
    echo  [OK] Celery Worker window closed.
) else (
    echo  [--] Celery Worker window was not running.
)

:: ?? Stop Redis (only if started by us) ??????????????????????
echo.
echo [4/4] Stopping Redis Server (AIA) window (if started by this script)...
tasklist /FI "WINDOWTITLE eq Redis Server (AIA)" 2>nul | find "cmd.exe" >nul 2>&1
if !errorlevel! equ 0 (
    echo  [INFO] Sending graceful SHUTDOWN to Redis before killing window...
    set "PYTHON_EXE=%~dp0venv\Scripts\python.exe"
    if exist "%PYTHON_EXE%" (
        "%PYTHON_EXE%" -c "import redis,os; r=redis.from_url(os.environ.get('CELERY_BROKER_URL','redis://127.0.0.1:6379/0')); r.shutdown(nosave=False)" >nul 2>&1
    )
    timeout /t 2 /nobreak >nul
    taskkill /FI "WINDOWTITLE eq Redis Server (AIA)" /F >nul 2>&1
    echo  [OK] Redis Server (AIA) window closed.
) else (
    echo  [--] Redis Server (AIA) window was not running (or was started externally).
    echo       External Redis instances are NOT touched.
)

echo.
echo  ============================================================
echo   All AIA-managed services stopped.
echo   External Redis/Celery instances (if any) were NOT affected.
echo  ============================================================
echo.
pause
