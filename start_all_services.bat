@echo off
setlocal enabledelayedexpansion
cd /d "%~dp0"

echo =======================================================
echo AI Invoice Assistant - Complete Services Startup
echo =======================================================

set "PYTHON_EXE=%~dp0venv\Scripts\python.exe"
set "WINGET_REDIS=%LOCALAPPDATA%\Microsoft\WinGet\Packages\taizod1024.redis-windows-fork_Microsoft.Winget.Source_8wekyb3d8bbwe\Redis-8.10.1-Windows-x64-msys2\redis-server.exe"

REM Step 1: Check Redis
echo [1/3] Checking Redis Broker on port 6379...
"%PYTHON_EXE%" scripts\check_redis.py >nul 2>&1
if !errorlevel! equ 0 (
    echo [OK] Redis is already running and responsive.
) else (
    echo [INFO] Starting Redis Server in background...
    if exist "%WINGET_REDIS%" (
        start "Redis Server (AI Invoice Assistant)" /min "%WINGET_REDIS%" --port 6379 --bind 127.0.0.1 --tcp-keepalive 300
    ) else (
        start "Redis Server (AI Invoice Assistant)" /min redis-server --port 6379 --bind 127.0.0.1 --tcp-keepalive 300
    )
    
    echo [INFO] Waiting for Redis to accept connections...
    set /a attempts=0
    :wait_redis
    set /a attempts+=1
    timeout /t 1 /nobreak >nul
    "%PYTHON_EXE%" scripts\check_redis.py >nul 2>&1
    if !errorlevel! equ 0 (
        echo [OK] Redis is verified online and responding to PING!
    ) else (
        if !attempts! leq 10 (
            goto wait_redis
        ) else (
            echo [ERROR] Redis failed to start within 10 seconds.
            pause
            exit /b 1
        )
    )
)

REM Step 2: Start Celery Worker
echo.
echo [2/3] Starting Celery Worker in a new window...
start "Celery Worker (AI Invoice Assistant)" cmd /k "cd /d "%~dp0" && run_celery.bat"

REM Step 3: Summary
echo.
echo [3/3] Background services launched successfully!
echo   - Redis Broker: Online (127.0.0.1:6379)
echo   - Celery Worker: Running in dedicated window (--pool=solo)
echo.
echo You can now run Django in this terminal:
echo   python manage.py runserver 8000
echo.
pause
