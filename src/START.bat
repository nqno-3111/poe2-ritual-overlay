@echo off
setlocal
cd /d "%~dp0"
title PoE2 Ritual Overlay
set "OK=import sys;sys.exit(0 if sys.version_info[:2]>=(3,10) and sys.maxsize>2**32 else 1)"
set "OK2=import sys;print('GOOD' if sys.version_info[:2]>=(3,10) and sys.maxsize>2**32 else 'OLD')"
set "LIB=import PySide6.QtWidgets, cv2, numpy, mss"
set "VPY=.venv\Scripts\python.exe"

rem A .venv copied from another PC does not work here: rebuild it
if exist "%VPY%" (
  "%VPY%" -c "%OK%" >nul 2>nul
  if errorlevel 1 (
    echo The .venv folder is from another PC or an old Python. Rebuilding...
    rmdir /s /q .venv
  )
)
if exist "%VPY%" goto libs

set "PY=py -3"
call :try
if "%FOUND%"=="1" goto make
set "PY=python"
call :try
if "%FOUND%"=="1" goto make
goto nopython

:try
rem Ask Python to print a word: an exit code alone is not reliable for missing commands
set "FOUND="
if exist "%TEMP%\ritual_py.txt" del "%TEMP%\ritual_py.txt" >nul 2>nul
%PY% -c "%OK2%" >"%TEMP%\ritual_py.txt" 2>nul
findstr /c:"GOOD" "%TEMP%\ritual_py.txt" >nul 2>nul
if not errorlevel 1 set "FOUND=1"
exit /b 0

:make
echo First run: creating environment...
%PY% -m venv .venv
if errorlevel 1 goto fail

:libs
if exist ".venv\installed.txt" (
  "%VPY%" -c "%LIB%" >nul 2>nul
  if not errorlevel 1 goto run
  del ".venv\installed.txt" >nul 2>nul
)
echo Downloading libraries, about 150 MB. Keep this window open...
"%VPY%" -m pip install --disable-pip-version-check --retries 10 --timeout 60 -r requirements.txt
if errorlevel 1 goto fail
echo Checking...
"%VPY%" -c "%LIB%"
if errorlevel 1 goto broken
echo ok> ".venv\installed.txt"

:run
start "" ".venv\Scripts\pythonw.exe" main.py
exit /b 0

:nopython
echo.
echo  Python 3.10 or newer (64-bit) was not found.
echo  1. Install it from https://www.python.org/downloads/
echo  2. Tick "Add python.exe to PATH"
echo  3. Run START.bat again
echo.
pause
exit /b 1

:broken
echo.
echo  Libraries installed but do not load.
echo  Windows N editions: install "Media Feature Pack" from Optional Features.
echo  Others: install https://aka.ms/vs/17/release/vc_redist.x64.exe
echo  Then run START.bat again.
echo.
pause
exit /b 1

:fail
echo.
echo  Setup failed. Check the internet connection and run START.bat again.
echo  If it still fails, take a picture of this window and send it to Claude.
echo.
pause
exit /b 1
