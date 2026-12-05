# Phone Remote fan helper: reads or sets the ASUS fan mode (MyASUS "Fan Profile", Fn+F).
#
# Runs as SYSTEM from the scheduled tasks PhoneRemote-Fan-<action>, which setup-fan.ps1 creates.
# setup-fan.ps1 copies this file to Program Files, where only administrators can change it, and
# each task passes one fixed action. It reads nothing that a normal program can write.
# The result goes to %ProgramData%\PhoneRemote\fan-status.json (only admins can write there;
# the agent reads it).

param([ValidateSet('status', 'whisper', 'standard', 'performance')][string]$Action = 'status')
$ErrorActionPreference = 'Stop'
$outDir = Join-Path $env:ProgramData 'PhoneRemote'
$out = Join-Path $outDir 'fan-status.json'

# ASUS "throttle thermal policy". Two device IDs exist, and they order the modes differently
# (the same table as Linux's asus-wmi driver). Vivobooks and Zenbooks use the first.
$Policies = @(
    @{ id = 0x00110019; map = @{ standard = 0; whisper = 1; performance = 2 } },  # Vivobook, Zenbook
    @{ id = 0x00120075; map = @{ standard = 0; performance = 1; whisper = 2 } }   # ROG, TUF
)
$PRESENT = 0x00010000  # set in the reply when the laptop has that setting

$result = [ordered]@{
    action = $Action; ok = $false; err = $null; mode = $null; raw = $null; devid = $null; tempC = $null
    at = [DateTimeOffset]::UtcNow.ToUnixTimeMilliseconds()
}
try {
    $inst = Get-CimInstance -Namespace root\WMI -ClassName AsusAtkWmi_WMNB | Select-Object -First 1
    if (-not $inst) { throw "This laptop doesn't offer ASUS fan modes." }
    $dsts = { param($id) [uint32](Invoke-CimMethod -InputObject $inst -MethodName DSTS -Arguments @{ Device_ID = [uint32]$id }).device_status }
    $pol = $null; $status = [uint32]0
    foreach ($p in $Policies) {
        $s = & $dsts $p.id
        if ($s -band $PRESENT) { $pol = $p; $status = $s; break }
    }
    if (-not $pol) { throw "This laptop doesn't offer ASUS fan modes." }
    if ($Action -ne 'status') {
        Invoke-CimMethod -InputObject $inst -MethodName DEVS -Arguments @{ Device_ID = [uint32]$pol.id; Control_status = [uint32]$pol.map[$Action] } | Out-Null
        Start-Sleep -Milliseconds 300
        $status = & $dsts $pol.id
    }
    $raw = [int]($status -band 0xFF)
    $result.raw = $raw
    $result.devid = '0x{0:X8}' -f $pol.id
    $result.mode = ($pol.map.GetEnumerator() | Where-Object { $_.Value -eq $raw } | Select-Object -First 1).Key
    if ($Action -eq 'status') { $result.ok = $true } else { $result.ok = ($result.mode -eq $Action) }
    if (-not $result.ok) { $result.err = "The laptop didn't switch the fan mode." }
}
catch { $result.err = $_.Exception.Message }

# CPU temperature from the firmware's thermal zones (best effort; some laptops report a fixed value)
try {
    $t = Get-CimInstance -Namespace root\WMI -ClassName MSAcpi_ThermalZoneTemperature -ErrorAction Stop |
        ForEach-Object { $_.CurrentTemperature / 10 - 273.15 } | Where-Object { $_ -gt 0 -and $_ -lt 120 } |
        Measure-Object -Maximum
    if ($t.Count) { $result.tempC = [math]::Round($t.Maximum) }
}
catch {}

New-Item -ItemType Directory -Force -Path $outDir | Out-Null
$tmp = "$out.tmp"
$result | ConvertTo-Json -Compress | Set-Content -Path $tmp -Encoding UTF8
Move-Item -Force $tmp $out
