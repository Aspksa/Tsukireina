@echo off
setlocal
cd /d "%~dp0"
set "PYTHONUTF8=1"
if exist "%~dp0runtime\python.exe" (
  "%~dp0runtime\python.exe" "%~dp0app.py"
) else (
  where py >nul 2>nul
  if not errorlevel 1 (
    py -3 "%~dp0app.py"
  ) else (
    where python >nul 2>nul
    if errorlevel 1 (
      echo Python 3.10+ is required. Install it or place python.exe in runtime.
      pause
      exit /b 1
    )
    python "%~dp0app.py"
  )
)
if errorlevel 1 pause
