@echo off
title Phone Remote - uninstall
set "DEST=%LOCALAPPDATA%\PhoneRemote"
rem Fan control (ASUS): its tasks and helper need admin rights to remove (one prompt)
schtasks /query /tn PhoneRemote-Fan-status >nul 2>nul
if not errorlevel 1 powershell -NoProfile -ExecutionPolicy Bypass -File "%~dp0agent\setup-fan.ps1" -Remove
rem Remove the task first, or it would start the agent again
schtasks /delete /tn PhoneRemote /f >nul 2>nul
powershell -NoProfile -Command "Get-CimInstance Win32_Process -Filter \"Name='pythonw.exe'\" | Where-Object { $_.CommandLine -like '*PhoneRemote\agent.py*' } | ForEach-Object { Stop-Process -Id $_.ProcessId -Force }"
reg delete "HKCU\Software\Microsoft\Windows\CurrentVersion\Run" /v PhoneRemote /f >nul 2>nul
if exist "%DEST%" rmdir /s /q "%DEST%"
echo Phone Remote has been removed from this laptop. Paired links no longer work.
pause
