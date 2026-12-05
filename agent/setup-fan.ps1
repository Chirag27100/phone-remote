# Sets up (or with -Remove, takes away) fan-mode control for Phone Remote on ASUS laptops.
# Needs administrator rights once: run it normally and it asks Windows for them (one prompt).
#
# What it creates:
#   C:\Program Files\PhoneRemote\fan.ps1         the helper (only admins can change it)
#   C:\ProgramData\PhoneRemote\fan-status.json   its answer (admins write, everyone reads)
#   tasks PhoneRemote-Fan-status / -whisper / -standard / -performance
#     run fan.ps1 as SYSTEM with one fixed action. The signed-in user may start them, not change them.

param([string]$UserSid, [switch]$Remove, [switch]$Elevated)
$ErrorActionPreference = 'Stop'
$Actions = 'status', 'whisper', 'standard', 'performance'

$isAdmin = ([Security.Principal.WindowsPrincipal][Security.Principal.WindowsIdentity]::GetCurrent()).IsInRole(
    [Security.Principal.WindowsBuiltInRole]::Administrator)
if (-not $isAdmin) {
    if ($Elevated) { Write-Host 'Administrator rights were not granted. Fan control was not changed.'; exit 1 }
    # Ask for admin rights once, passing along who the tasks are for
    $sid = [Security.Principal.WindowsIdentity]::GetCurrent().User.Value
    $argList = @('-NoProfile', '-ExecutionPolicy', 'Bypass', '-File', "`"$PSCommandPath`"", '-Elevated', '-UserSid', $sid)
    if ($Remove) { $argList += '-Remove' }
    try { $p = Start-Process powershell -Verb RunAs -Wait -PassThru -WindowStyle Hidden -ArgumentList $argList }
    catch { Write-Host 'Administrator rights were not granted. Fan control was not changed.'; exit 1 }
    exit $p.ExitCode
}

$prog = Join-Path $env:ProgramFiles 'PhoneRemote'
$data = Join-Path $env:ProgramData 'PhoneRemote'
$svc = New-Object -ComObject Schedule.Service
$svc.Connect()
$root = $svc.GetFolder('\')
# The resident helper first (stop it, so the new version is the one that runs)
try { $root.GetTask('PhoneRemote-Fan-serve').Stop(0) } catch {}
foreach ($a in @($Actions) + 'serve') { try { $root.DeleteTask("PhoneRemote-Fan-$a", 0) } catch {} }

if ($Remove) {
    Remove-Item -Recurse -Force $prog, $data -ErrorAction SilentlyContinue
    Write-Host 'Fan control removed.'
    exit 0
}

if ($UserSid -notmatch '^S-1-5-21-\d+-\d+-\d+-\d+$') { Write-Host 'Unexpected user id; nothing was set up.'; exit 1 }
if (-not (Get-CimInstance -Namespace root\WMI -ClassName AsusAtkWmi_WMNB -ErrorAction SilentlyContinue)) {
    Write-Host "This laptop doesn't offer ASUS fan modes. Nothing was set up."
    exit 2
}

New-Item -ItemType Directory -Force -Path $prog, $data | Out-Null
Copy-Item -Force (Join-Path $PSScriptRoot 'fan.ps1') (Join-Path $prog 'fan.ps1')
# Program Files is admin-only already. The answer folder: SYSTEM and admins change it, users only read.
icacls $data /inheritance:r /grant:r '*S-1-5-18:(OI)(CI)F' '*S-1-5-32-544:(OI)(CI)F' '*S-1-5-32-545:(OI)(CI)RX' | Out-Null

# SYSTEM and admins: full control. The signed-in user: read and run, nothing else.
$sddl = "D:(A;;FA;;;SY)(A;;FA;;;BA)(A;;GRGX;;;$UserSid)"
foreach ($a in $Actions) {
    $def = $svc.NewTask(0)
    $def.RegistrationInfo.Description = "Phone Remote: fan mode ($a). Started by the Phone Remote agent when you change it from your phone."
    $def.Settings.Hidden = $true
    $def.Settings.AllowDemandStart = $true
    $def.Settings.ExecutionTimeLimit = 'PT1M'
    $def.Settings.DisallowStartIfOnBatteries = $false
    $def.Settings.StopIfGoingOnBatteries = $false
    $def.Settings.MultipleInstances = 2  # a second start while one runs is ignored
    $def.Principal.UserId = 'S-1-5-18'   # SYSTEM
    $def.Principal.LogonType = 5         # service account
    $def.Principal.RunLevel = 1          # highest
    $x = $def.Actions.Create(0)
    $x.Path = "$env:SystemRoot\System32\WindowsPowerShell\v1.0\powershell.exe"
    $x.Arguments = "-NoProfile -NonInteractive -ExecutionPolicy Bypass -File `"$prog\fan.ps1`" -Action $a"
    $root.RegisterTaskDefinition("PhoneRemote-Fan-$a", $def, 6, 'SYSTEM', $null, 5, $sddl) | Out-Null
}
# The resident helper: starts with Windows, waits for the agent's signals (Global\PhoneRemoteFan-*),
# and is started again within a minute if it ever stops. The one-shot tasks above stay as a fallback.
$def = $svc.NewTask(0)
$def.RegistrationInfo.Description = 'Phone Remote: fast fan-mode changes from your phone (waits for the agent to ask).'
$def.Settings.Hidden = $true
$def.Settings.AllowDemandStart = $true
$def.Settings.ExecutionTimeLimit = 'PT0S'   # no time limit
$def.Settings.DisallowStartIfOnBatteries = $false
$def.Settings.StopIfGoingOnBatteries = $false
$def.Settings.MultipleInstances = 2
$def.Settings.RestartInterval = 'PT1M'
$def.Settings.RestartCount = 999
$def.Triggers.Create(8) | Out-Null       # at startup
$def.Principal.UserId = 'S-1-5-18'
$def.Principal.LogonType = 5
$def.Principal.RunLevel = 1
$x = $def.Actions.Create(0)
$x.Path = "$env:SystemRoot\System32\WindowsPowerShell\v1.0\powershell.exe"
$x.Arguments = "-NoProfile -NonInteractive -ExecutionPolicy Bypass -File `"$prog\fan.ps1`" -Action serve -UserSid $UserSid"
$root.RegisterTaskDefinition('PhoneRemote-Fan-serve', $def, 6, 'SYSTEM', $null, 5, $sddl) | Out-Null
$root.GetTask('PhoneRemote-Fan-serve').Run($null) | Out-Null
Write-Host 'Fan control is set up.'
exit 0
