@echo off
setlocal
cd /d "%~dp0"
chcp 65001 >nul
set "PYTHONUTF8=1"
if exist ".venv\Scripts\python.exe" (
  ".venv\Scripts\python.exe" -X utf8 start.py %*
  goto finish
)
where py >nul 2>nul
if errorlevel 1 goto usepython
py -3.12 -V >nul 2>nul
if errorlevel 1 goto usepy
py -3.12 -X utf8 start.py %*
goto finish
:usepy
py -3 -X utf8 start.py %*
goto finish
:usepython
where python >nul 2>nul
if errorlevel 1 (
  echo Please install Python 3.12 x64 from https://www.python.org/downloads/
  pause
  exit /b 1
)
python -X utf8 start.py %*
:finish
if errorlevel 1 pause
endlocal
