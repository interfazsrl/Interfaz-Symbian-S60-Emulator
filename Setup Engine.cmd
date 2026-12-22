@echo off
setlocal
cd /d "%~dp0"
if exist "runtime\python.exe" (
  "runtime\python.exe" -B -X utf8 -u setup_engine.py %*
) else (
  python -B -X utf8 -u setup_engine.py %*
)
set "result=%errorlevel%"
if "%~1"=="" pause
exit /b %result%
