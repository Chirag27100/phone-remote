@echo off
title Phone Remote - pair
set "DEST=%LOCALAPPDATA%\PhoneRemote"
if not exist "%DEST%\agent.py" (
  echo Phone Remote is not installed yet. Run install.bat first.
  pause
  exit /b 1
)

"%DEST%\venv\Scripts\python.exe" "%DEST%\agent.py" --pair %*

if /i "%~1"=="--new-key" (
  rem Restart the agent so it uses the new key. Old links stop working.
  powershell -NoProfile -Command "Get-CimInstance Win32_Process -Filter \"Name='pythonw.exe'\" | Where-Object { $_.CommandLine -like '*PhoneRemote\agent.py*' } | ForEach-Object { Stop-Process -Id $_.ProcessId -Force }"
  start "" "%DEST%\venv\Scripts\pythonw.exe" "%DEST%\agent.py"
  echo Old links no longer work. Pair your phone again with the new one.
)
pause
