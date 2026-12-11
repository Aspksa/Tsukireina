@echo off
setlocal EnableExtensions DisableDelayedExpansion
chcp 65001 >nul
pushd "%~dp0" || (
  echo ERROR: Cannot open project directory.
  pause
  exit /b 1
)
title Tsukireina - Local launcher
set "PYTHONUTF8=1"
set "PYEXE="
set "PYARGS="
if not exist "data\" mkdir "data"
if not exist "data\" (
  echo ERROR: Cannot create data directory.
  goto fail
)
set "LOG=%CD%\data\launcher.log"
>"%LOG%" echo Tsukireina launcher
if not exist "app.py" (
  echo ERROR: app.py is missing. Extract the entire project.
  goto fail
)

rem Prefer portable and real installed interpreters; do not trust a stale py launcher.
call :probe "%CD%\runtime\python.exe"
call :probe "%CD%\runtime\python\python.exe"
call :probe "%LOCALAPPDATA%\Programs\Python\Python313\python.exe"
call :probe "%LOCALAPPDATA%\Programs\Python\Python314\python.exe"
for /d %%D in ("%LOCALAPPDATA%\Programs\Python\Python*" "%ProgramFiles%\Python*" "%SystemDrive%\Python*") do call :probe "%%~fD\python.exe"
if defined PYEXE goto run

rem Test PATH entries; skip Microsoft Store execution aliases.
for /f "delims=" %%P in ('where python.exe 2^>nul') do call :pathprobe "%%P"
if defined PYEXE goto run

rem A registered Python version may work even when py -3 points to a deleted version.
for /f "delims=" %%P in ('where py.exe 2^>nul') do call :launcher "%%P"
if defined PYEXE goto run

echo ERROR: No working Python 3.10+ with SQLite was found.
echo Install Python from https://www.python.org/downloads/windows/
echo Or put a complete compatible Python runtime in the runtime folder.
echo Diagnostic log: "%LOG%"
goto fail

:pathprobe
if /i "%~dp1"=="%LOCALAPPDATA%\Microsoft\WindowsApps\" exit /b 0
call :probe "%~1"
exit /b 0

:launcher
if /i "%~dp1"=="%LOCALAPPDATA%\Microsoft\WindowsApps\" exit /b 0
for %%V in (3.13 3.14 3.12 3.11 3.10 3) do call :probe "%~1" "-%%V"
exit /b 0

:probe
if defined PYEXE exit /b 0
if not exist "%~1" exit /b 0
>>"%LOG%" echo Testing "%~1" %~2
"%~1" %~2 -c "import sys,sqlite3,http.server,webbrowser; sys.exit(0 if sys.version_info >= (3,10) else 1)" >>"%LOG%" 2>&1
if errorlevel 1 exit /b 0
set "PYEXE=%~1"
set "PYARGS=%~2"
>>"%LOG%" echo Selected "%~1" %~2
exit /b 0

:run
echo Starting Tsukireina...
echo Python: "%PYEXE%" %PYARGS%
"%PYEXE%" %PYARGS% -u "%CD%\app.py"
set "RC=%ERRORLEVEL%"
>>"%LOG%" echo Application exit code: %RC%
if not "%RC%"=="0" (
  echo ERROR: Application exited with code %RC%.
  echo Check the error above and data\app.log.
  pause
)
popd
exit /b %RC%

:fail
pause
popd
exit /b 1
