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
rem --no-cache-dir: don't keep copies of downloaded packages around (they only waste disk)
"%DEST%\venv\Scripts\python.exe" -m pip install -q --disable-pip-version-check --no-cache-dir -r agent\requirements.txt
if errorlevel 1 (
  echo Could not install the required packages. Check your internet connection and try again.
  pause
  exit /b 1
)
copy /y agent\*.py "%DEST%\" >nul

rem Stop an older copy of the agent, if one is running
powershell -NoProfile -Command "Get-CimInstance Win32_Process -Filter \"Name='pythonw.exe'\" | Where-Object { $_.CommandLine -like '*PhoneRemote\agent.py*' } | ForEach-Object { Stop-Process -Id $_.ProcessId -Force }"

rem Start automatically (hidden) every time you sign in, and again within a minute if it ever stops
"%DEST%\venv\Scripts\python.exe" "%DEST%\agent.py" --register-task
if errorlevel 1 (
  rem Task Scheduler said no: fall back to plain start-at-sign-in
  reg add "HKCU\Software\Microsoft\Windows\CurrentVersion\Run" /v PhoneRemote /t REG_SZ /d "\"%DEST%\venv\Scripts\pythonw.exe\" \"%DEST%\agent.py\"" /f >nul
  start "" "%DEST%\venv\Scripts\pythonw.exe" "%DEST%\agent.py"
) else (
  reg delete "HKCU\Software\Microsoft\Windows\CurrentVersion\Run" /v PhoneRemote /f >nul 2>nul
  schtasks /run /tn PhoneRemote >nul
)

rem ASUS laptops: offer fan-mode control (Whisper / Standard / Performance). Needs one admin prompt.
powershell -NoProfile -Command "if (Get-CimClass -Namespace root\WMI -ClassName AsusAtkWmi_WMNB -ErrorAction SilentlyContinue) { exit 0 } else { exit 1 }"
if not errorlevel 1 (
  schtasks /query /tn PhoneRemote-Fan-status >nul 2>nul
  if errorlevel 1 (
    echo.
    echo This ASUS laptop's fan mode can be changed from your phone. Windows will ask for admin rights once.
    choice /c YN /m "Set up fan control"
    if not errorlevel 2 powershell -NoProfile -ExecutionPolicy Bypass -File "%~dp0agent\setup-fan.ps1"
  ) else (
    rem Already set up: refresh the helper with this version, one admin prompt
    powershell -NoProfile -ExecutionPolicy Bypass -File "%~dp0agent\setup-fan.ps1"
  )
)

echo.
echo Done. The agent now runs in the background, starts by itself when you sign in,
echo and is restarted within a minute if it ever stops.
"%DEST%\venv\Scripts\python.exe" "%DEST%\agent.py" --pair
pause
