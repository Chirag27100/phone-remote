@echo off
title Phone Remote - uninstall
set "DEST=%LOCALAPPDATA%\PhoneRemote"
rem Fan control (ASUS): its tasks and helper need admin rights to remove (one prompt)
schtasks /query /tn PhoneRemote-Fan-status >nul 2>nul
if not errorlevel 1 powershell -NoProfile -ExecutionPolicy Bypass -File "%~dp0agent\setup-fan.ps1" -Remove
rem Remove every way it starts by itself first, or it would start the agent again
schtasks /delete /tn PhoneRemote /f >nul 2>nul
reg delete "HKCU\Software\Microsoft\Windows\CurrentVersion\Run" /v PhoneRemote /f >nul 2>nul
del "%APPDATA%\Microsoft\Windows\Start Menu\Programs\Startup\Phone Remote.lnk" >nul 2>nul
rem Stop the agent and its screen preview helper
powershell -NoProfile -Command "Get-CimInstance Win32_Process | Where-Object { $_.Name -like 'python*' -and $_.CommandLine -like '*PhoneRemote*' } | ForEach-Object { Stop-Process -Id $_.ProcessId -Force -ErrorAction SilentlyContinue }"
timeout /t 2 /nobreak >nul
if exist "%DEST%" rmdir /s /q "%DEST%"
if exist "%DEST%" (
  echo Some files couldn't be removed yet. Restart the laptop and run uninstall.bat again.
) else (
  echo Phone Remote has been removed from this laptop. Paired links no longer work.
)
pause
