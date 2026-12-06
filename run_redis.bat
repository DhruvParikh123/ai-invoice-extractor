@echo off
setlocal enabledelayedexpansion
cd /d "%~dp0"

echo =======================================================
echo AI Invoice Assistant - Redis Server Launcher
echo =======================================================

REM 1. Check if Redis is already running
if exist "venv\Scripts\python.exe" (
    "venv\Scripts\python.exe" scripts\check_redis.py >nul 2>&1
    if !errorlevel! equ 0 (
        echo [INFO] Redis server is ALREADY running and responding on port 6379.
        echo No action needed. Press any key to exit.
        pause
        exit /b 0
    )
)

REM 2. Locate redis-server.exe
set "REDIS_EXE="
set "WINGET_REDIS=%LOCALAPPDATA%\Microsoft\WinGet\Packages\taizod1024.redis-windows-fork_Microsoft.Winget.Source_8wekyb3d8bbwe\Redis-8.10.1-Windows-x64-msys2\redis-server.exe"

if exist "%WINGET_REDIS%" (
    set "REDIS_EXE=%WINGET_REDIS%"
) else (
    where redis-server >nul 2>&1
    if !errorlevel! equ 0 (
        set "REDIS_EXE=redis-server"
    )
)

if "%REDIS_EXE%"=="" (
    echo [ERROR] Could not find redis-server.exe!
    echo Please install Redis for Windows via winget:
    echo   winget install taizod1024.redis-windows-fork
    pause
    exit /b 1
)

echo [INFO] Starting Redis Server on 127.0.0.1:6379 using:
echo "%REDIS_EXE%"
echo.
"%REDIS_EXE%" --port 6379 --bind 127.0.0.1 --tcp-keepalive 300
pause
