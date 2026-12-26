@echo off
setlocal
cd /d "%~dp0" || goto missing
if not exist "machine.py" (
    cd /d "%~dp0.." || goto missing
)
if not exist "machine.py" goto missing
if not exist "studio\import_report.py" goto missing
if exist "runtime\python.exe" (
    "runtime\python.exe" -I -B -X utf8 -m studio.import_report
) else (
    if not exist "tools\Import report.cmd" goto missing
    python -B -X utf8 -m studio.import_report
)
set "reportExitCode=%errorlevel%"
pause
exit /b %reportExitCode%
:missing
echo Extract the ZIP next to Interfaz Symbian S60 Emulator.exe.
pause
exit /b 1
