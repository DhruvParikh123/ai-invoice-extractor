@echo off
setlocal enabledelayedexpansion
cd /d "%~dp0"

set "PYTHON_EXE=%~dp0venv\Scripts\python.exe"
if not exist "%PYTHON_EXE%" (
    echo [ERROR] Virtual environment Python not found at: %PYTHON_EXE%
    pause
    exit /b 1
)

REM If arguments were passed directly from CLI, run them immediately
if not "%~1"=="" (
    "%PYTHON_EXE%" run_e2e_tests.py --headed %*
    goto end
)

echo ========================================================================
echo   AI INVOICE ASSISTANT - VISIBLE (HEADED) SELENIUM TEST RUNNER
echo ========================================================================
echo   Running tests with visible Chrome browser on your screen.
echo   You can watch the automated interactions in real time.
echo ========================================================================
echo.
echo Select which test suite you would like to watch:
echo.
echo   [1] Run Complete Test Suite (All 58 Tests)
echo   [2] Authentication and Roles (Login, Logout, Guard restrictions)
echo   [3] Invoice Lifecycle Workflow (Approve, Reject, Request changes, Pay)
echo   [4] Company Portal Navigation (11+ pages, desktop/mobile responsive)
echo   [5] Super Admin Platform Portal (All 11 pages, metrics, impersonation)
echo   [6] Documents and Multi-Tenant Isolation
echo   [7] Reports and Financial Analytics
echo   [8] Background Jobs, Redis/Celery, and Resilience
echo.
set /p choice="Enter your choice (1-8, default is 1): "

if "%choice%"=="" set choice=1
if "%choice%"=="1" (
    echo.
    echo [Running] Full E2E Test Suite in visible Chrome...
    "%PYTHON_EXE%" run_e2e_tests.py --headed
) else if "%choice%"=="2" (
    echo.
    echo [Running] Authentication & Roles in visible Chrome...
    "%PYTHON_EXE%" run_e2e_tests.py --headed -k "auth"
) else if "%choice%"=="3" (
    echo.
    echo [Running] Invoice Lifecycle Workflow in visible Chrome...
    "%PYTHON_EXE%" run_e2e_tests.py --headed -k "invoices"
) else if "%choice%"=="4" (
    echo.
    echo [Running] Company Portal Navigation in visible Chrome...
    "%PYTHON_EXE%" run_e2e_tests.py --headed -k "navigation"
) else if "%choice%"=="5" (
    echo.
    echo [Running] Super Admin Platform in visible Chrome...
    "%PYTHON_EXE%" run_e2e_tests.py --headed -k "superadmin"
) else if "%choice%"=="6" (
    echo.
    echo [Running] Documents & Multi-Tenant in visible Chrome...
    "%PYTHON_EXE%" run_e2e_tests.py --headed -k "documents"
) else if "%choice%"=="7" (
    echo.
    echo [Running] Reports & Analytics in visible Chrome...
    "%PYTHON_EXE%" run_e2e_tests.py --headed -k "reports"
) else if "%choice%"=="8" (
    echo.
    echo [Running] Background Jobs & Resilience in visible Chrome...
    "%PYTHON_EXE%" run_e2e_tests.py --headed -k "background_jobs"
) else (
    echo [Invalid selection] Running full test suite...
    "%PYTHON_EXE%" run_e2e_tests.py --headed
)

:end
echo.
echo ========================================================================
echo   Execution finished! Review the HTML report in your browser:
echo   file:///%~dp0reports\report.html
echo ========================================================================
echo.
pause
