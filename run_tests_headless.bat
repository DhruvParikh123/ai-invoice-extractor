@echo off
setlocal enabledelayedexpansion
cd /d "%~dp0"

echo ========================================================================
echo   AI INVOICE ASSISTANT - HEADLESS SELENIUM TEST RUNNER
echo ========================================================================

set "PYTHON_EXE=%~dp0venv\Scripts\python.exe"
if not exist "%PYTHON_EXE%" (
    echo [ERROR] Virtual environment Python not found at: %PYTHON_EXE%
    pause
    exit /b 1
)

"%PYTHON_EXE%" run_e2e_tests.py %*

echo.
echo ========================================================================
echo   Execution finished! Review the HTML report in your browser:
echo   file:///%~dp0reports\report.html
echo ========================================================================
echo.
pause
