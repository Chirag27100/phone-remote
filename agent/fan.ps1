# Phone Remote fan helper: reads or sets the ASUS fan mode (MyASUS "Fan Profile", Fn+F).
#
# Runs as SYSTEM from scheduled tasks that setup-fan.ps1 creates. setup-fan.ps1 copies this file
# to Program Files, where only administrators can change it. It reads nothing a normal program
# can write. The answer goes to %ProgramData%\PhoneRemote\fan-status.json (only admins can
# write there; the agent reads it).
#
#   -Action serve        stay running and wait for a signal (fast: ~0.1 s per change). Signals are
#                        the named events Global\PhoneRemoteFan-<action>; only the signed-in user
#                        may set them, and an event carries no data, just "do this one action".
#   -Action <action>     do one action and exit (the slower fallback, ~2 s).

param(
    [ValidateSet('serve', 'status', 'whisper', 'standard', 'performance')][string]$Action = 'status',
    [string]$UserSid
)
$ErrorActionPreference = 'Stop'
$outDir = Join-Path $env:ProgramData 'PhoneRemote'
$out = Join-Path $outDir 'fan-status.json'
$Actions = 'status', 'whisper', 'standard', 'performance'

# ASUS "throttle thermal policy". Two device IDs exist, and they order the modes differently
# (the same table as Linux's asus-wmi driver). Vivobooks and Zenbooks use the first.
$Policies = @(
    @{ id = 0x00110019; map = @{ standard = 0; whisper = 1; performance = 2 } },  # Vivobook, Zenbook
    @{ id = 0x00120075; map = @{ standard = 0; performance = 1; whisper = 2 } }   # ROG, TUF
)
$PRESENT = 0x00010000  # set in the reply when the laptop has that setting
$script:inst = $null

function Get-Dsts($id) {
    [uint32](Invoke-CimMethod -InputObject $script:inst -MethodName DSTS -Arguments @{ Device_ID = [uint32]$id }).device_status
}

function Get-TempC {
    # CPU temperature from the firmware's thermal zones (best effort; some laptops report a fixed value)
    try {
        $t = Get-CimInstance -Namespace root\WMI -ClassName MSAcpi_ThermalZoneTemperature -ErrorAction Stop |
            ForEach-Object { $_.CurrentTemperature / 10 - 273.15 } | Where-Object { $_ -gt 0 -and $_ -lt 120 } |
            Measure-Object -Maximum
        if ($t.Count) { return [math]::Round($t.Maximum) }
    }
    catch {}
    return $null
}

function Invoke-FanAction([string]$act) {
    $result = [ordered]@{ action = $act; ok = $false; err = $null; mode = $null; raw = $null; devid = $null; tempC = $null; at = 0 }
    try {
        if (-not $script:inst) {
            $script:inst = Get-CimInstance -Namespace root\WMI -ClassName AsusAtkWmi_WMNB | Select-Object -First 1
        }
        if (-not $script:inst) { throw "This laptop doesn't offer ASUS fan modes." }
        $pol = $null; $status = [uint32]0
        foreach ($p in $Policies) {
            $s = Get-Dsts $p.id
            if ($s -band $PRESENT) { $pol = $p; $status = $s; break }
        }
        if (-not $pol) { throw "This laptop doesn't offer ASUS fan modes." }
        if ($act -ne 'status') {
            Invoke-CimMethod -InputObject $script:inst -MethodName DEVS -Arguments @{ Device_ID = [uint32]$pol.id; Control_status = [uint32]$pol.map[$act] } | Out-Null
            $status = Get-Dsts $pol.id
            if (($status -band 0xFF) -ne $pol.map[$act]) { Start-Sleep -Milliseconds 200; $status = Get-Dsts $pol.id }
        }
        $raw = [int]($status -band 0xFF)
        $result.raw = $raw
        $result.devid = '0x{0:X8}' -f $pol.id
        $result.mode = ($pol.map.GetEnumerator() | Where-Object { $_.Value -eq $raw } | Select-Object -First 1).Key
        if ($act -eq 'status') { $result.ok = $true } else { $result.ok = ($result.mode -eq $act) }
        if (-not $result.ok) { $result.err = "The laptop didn't switch the fan mode." }
    }
    catch {
        $result.err = $_.Exception.Message
        $script:inst = $null  # look it up again next time
    }
    $result.tempC = Get-TempC
    $result.at = [DateTimeOffset]::UtcNow.ToUnixTimeMilliseconds()
    New-Item -ItemType Directory -Force -Path $outDir | Out-Null
    $tmp = "$out.tmp"
    $result | ConvertTo-Json -Compress | Set-Content -Path $tmp -Encoding UTF8
    Move-Item -Force $tmp $out
}

if ($Action -ne 'serve') {
    Invoke-FanAction $Action
    exit 0
}

# ---- serve: wait for signals from the agent -----------------------------------------------
if ($UserSid -notmatch '^S-1-5-21-\d+-\d+-\d+-\d+$') { exit 1 }
$sec = New-Object System.Security.AccessControl.EventWaitHandleSecurity
$full = [System.Security.AccessControl.EventWaitHandleRights]::FullControl
$signal = [System.Security.AccessControl.EventWaitHandleRights]'Modify, Synchronize'
$allow = [System.Security.AccessControl.AccessControlType]::Allow
foreach ($sid in 'S-1-5-18', 'S-1-5-32-544') {
    $sec.AddAccessRule((New-Object System.Security.AccessControl.EventWaitHandleAccessRule(
        (New-Object System.Security.Principal.SecurityIdentifier $sid), $full, $allow)))
}
$sec.AddAccessRule((New-Object System.Security.AccessControl.EventWaitHandleAccessRule(
    (New-Object System.Security.Principal.SecurityIdentifier $UserSid), $signal, $allow)))

$events = foreach ($a in $Actions) {
    $created = $false
    New-Object System.Threading.EventWaitHandle($false, [System.Threading.EventResetMode]::AutoReset,
        "Global\PhoneRemoteFan-$a", [ref]$created, $sec)
}
Invoke-FanAction 'status'  # also says "ready"
while ($true) {
    $i = [System.Threading.WaitHandle]::WaitAny([System.Threading.WaitHandle[]]$events)
    Invoke-FanAction $Actions[$i]
}
