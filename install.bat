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

rem Settings, logs and Python live in PhoneRemote\, the laptop app's own files in PhoneRemote\app\
set "DEST=%LOCALAPPDATA%\PhoneRemote"
set "APP=%DEST%\app"
if not exist "%APP%" mkdir "%APP%"

echo Setting up Phone Remote (first time takes a minute)...
if not exist "%DEST%\venv\Scripts\pythonw.exe" py -3 -m venv "%DEST%\venv"
rem --no-cache-dir: don't keep copies of downloaded packages around (they only waste disk)
"%DEST%\venv\Scripts\python.exe" -m pip install -q --disable-pip-version-check --no-cache-dir -r agent\requirements.txt
if errorlevel 1 (
  echo Could not install the required packages. Check your internet connection and try again.
  pause
  exit /b 1
)

rem Stop an older copy of the agent (and its screen preview helper), wherever it was installed
powershell -NoProfile -Command "Get-CimInstance Win32_Process | Where-Object { $_.Name -like 'python*' -and $_.CommandLine -like '*PhoneRemote*' } | ForEach-Object { Stop-Process -Id $_.ProcessId -Force -ErrorAction SilentlyContinue }"

copy /y agent\*.py "%APP%\" >nul
if errorlevel 1 goto copyfailed
copy /y agent\*.ps1 "%APP%\" >nul
if errorlevel 1 goto copyfailed
rem Older versions kept the app next to the settings: remove those copies
del /q "%DEST%\*.py" >nul 2>nul
if exist "%DEST%\__pycache__" rmdir /s /q "%DEST%\__pycache__" >nul 2>nul

rem Start automatically (hidden) every time you sign in, and again within a minute if it ever stops
reg delete "HKCU\Software\Microsoft\Windows\CurrentVersion\Run" /v PhoneRemote /f >nul 2>nul
"%DEST%\venv\Scripts\python.exe" "%APP%\agent.py" --register-task
if errorlevel 1 goto startupshortcut
powershell -NoProfile -ExecutionPolicy Bypass -File "%APP%\autostart.ps1" -Remove
schtasks /run /tn PhoneRemote >nul
goto started

:startupshortcut
rem Task Scheduler said no: a shortcut in the Startup folder instead
echo Using a Startup-folder shortcut instead.
powershell -NoProfile -ExecutionPolicy Bypass -File "%APP%\autostart.ps1"
start "" "%DEST%\venv\Scripts\pythonw.exe" "%APP%\agent.py"

:started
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
    rem Already set up: refresh the helper only if this version changed it (one admin prompt)
    fc /b "%~dp0agent\fan.ps1" "%ProgramFiles%\PhoneRemote\fan.ps1" >nul 2>nul
    if errorlevel 1 powershell -NoProfile -ExecutionPolicy Bypass -File "%~dp0agent\setup-fan.ps1"
  )
)

echo.
echo Done. The agent now runs in the background, starts by itself when you sign in,
echo and is restarted within a minute if it ever stops.
"%DEST%\venv\Scripts\python.exe" "%APP%\agent.py" --pair
pause
exit /b 0

:copyfailed
echo.
echo Could not copy the app's files into %APP%
echo Something still has them open. Restart the laptop and run install.bat again.
pause
exit /b 1
