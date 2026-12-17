@echo off
title Phone Remote - pair
set "DEST=%LOCALAPPDATA%\PhoneRemote"
set "AGENT=%DEST%\app\agent.py"
if not exist "%AGENT%" (
  echo Phone Remote is not installed yet, or is an older version. Run install.bat first.
  pause
  exit /b 1
)

"%DEST%\venv\Scripts\python.exe" "%AGENT%" --pair %*

if /i "%~1"=="--new-key" (
  rem Restart the agent so it uses the new key. Old links stop working.
  powershell -NoProfile -Command "Get-CimInstance Win32_Process | Where-Object { $_.Name -like 'python*' -and $_.CommandLine -like '*PhoneRemote*agent.py*' } | ForEach-Object { Stop-Process -Id $_.ProcessId -Force }"
  start "" "%DEST%\venv\Scripts\pythonw.exe" "%AGENT%"
  echo Old links no longer work. Pair your phone again with the new one.
)
pause
