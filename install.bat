@echo off
title Phone Remote - install
cd /d "%~dp0"

where py >nul 2>nul
if errorlevel 1 (
  echo Python is not installed. Get it from https://www.python.org/downloads/
  echo During install, tick "Add python.exe to PATH". Then run this again.
  pause
  exit /b 1
)

set "DEST=%LOCALAPPDATA%\PhoneRemote"
if not exist "%DEST%" mkdir "%DEST%"

echo Setting up Phone Remote (first time takes a minute)...
if not exist "%DEST%\venv\Scripts\pythonw.exe" py -3 -m venv "%DEST%\venv"
"%DEST%\venv\Scripts\python.exe" -m pip install -q --disable-pip-version-check -r agent\requirements.txt
if errorlevel 1 (
  echo Could not install the required packages. Check your internet connection and try again.
  pause
  exit /b 1
)
copy /y agent\agent.py "%DEST%\agent.py" >nul
copy /y agent\windows.py "%DEST%\windows.py" >nul
copy /y agent\pointer.py "%DEST%\pointer.py" >nul
copy /y agent\gamepad.py "%DEST%\gamepad.py" >nul

rem Stop an older copy of the agent, if one is running
powershell -NoProfile -Command "Get-CimInstance Win32_Process -Filter \"Name='pythonw.exe'\" | Where-Object { $_.CommandLine -like '*PhoneRemote\agent.py*' } | ForEach-Object { Stop-Process -Id $_.ProcessId -Force }"

rem Start automatically (hidden) every time you sign in to Windows
reg add "HKCU\Software\Microsoft\Windows\CurrentVersion\Run" /v PhoneRemote /t REG_SZ /d "\"%DEST%\venv\Scripts\pythonw.exe\" \"%DEST%\agent.py\"" /f >nul

rem Start it now
start "" "%DEST%\venv\Scripts\pythonw.exe" "%DEST%\agent.py"

echo.
echo Done. The agent now runs in the background and starts by itself when you sign in.
"%DEST%\venv\Scripts\python.exe" "%DEST%\agent.py" --pair
pause
