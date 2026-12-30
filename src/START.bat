@echo off
setlocal
cd /d "%~dp0"
title PoE2 Ritual Overlay
set "PY="
where py >nul 2>nul && set "PY=py -3"
if not defined PY (
  python --version >nul 2>nul && set "PY=python"
)
if not defined PY (
  echo.
  echo  Python not found.
  echo  Install it from https://www.python.org/downloads/
  echo  Tick "Add python.exe to PATH", then run START.bat again.
  echo.
  pause
  exit /b 1
)
if not exist ".venv\Scripts\python.exe" (
  echo First run: creating environment...
  %PY% -m venv .venv
  if errorlevel 1 goto fail
)
if not exist ".venv\installed.txt" (
  echo First run: downloading libraries, about 150 MB...
  ".venv\Scripts\python.exe" -m pip install --disable-pip-version-check -r requirements.txt
  if errorlevel 1 goto fail
  echo ok> ".venv\installed.txt"
)
start "" ".venv\Scripts\pythonw.exe" main.py
exit /b 0
:fail
echo.
echo  Setup failed. Take a picture of this window and send it to Claude.
pause
exit /b 1
