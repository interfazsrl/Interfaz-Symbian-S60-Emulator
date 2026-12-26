@echo off
setlocal
set "reportScript=%~dp0startup_report.py"
if exist "%~dp0machine.py" (
    cd /d "%~dp0" || goto missing
) else if exist "%reportScript%" (
    cd /d "%~dp0..\.." || goto missing
) else (
    cd /d "%~dp0.." || goto missing
    set "reportScript=%~dp0..\startup_report.py"
)
if not exist "machine.py" goto missing
if not exist "%reportScript%" goto missing
if exist "runtime\python.exe" (
    "runtime\python.exe" -I -B "%reportScript%"
) else (
    if not exist "tools\Startup report.cmd" goto missing
    python -B "%reportScript%"
)
set "reportExitCode=%errorlevel%"
pause
exit /b %reportExitCode%
:missing
echo Extract both files next to Interfaz Symbian S60 Emulator.exe.
pause
exit /b 1
