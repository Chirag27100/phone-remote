# Phone Remote: start the agent at sign-in through a shortcut in your Startup folder.
# install.bat uses this when Task Scheduler refuses (some PCs don't let a normal account create
# tasks). The shortcut shows in Task Manager > Startup apps, where it can be turned off.
#   autostart.ps1            create (or update) the shortcut
#   autostart.ps1 -Remove    remove it
param([switch]$Remove)
$ErrorActionPreference = 'Stop'
$lnk = Join-Path ([Environment]::GetFolderPath('Startup')) 'Phone Remote.lnk'
if ($Remove) {
    Remove-Item -LiteralPath $lnk -ErrorAction SilentlyContinue
    exit 0
}
$app = $PSScriptRoot                            # ...\PhoneRemote\app
$pyw = Join-Path (Split-Path $app) 'venv\Scripts\pythonw.exe'
$agent = Join-Path $app 'agent.py'
if (-not (Test-Path -LiteralPath $pyw) -or -not (Test-Path -LiteralPath $agent)) {
    Write-Host 'Phone Remote is not installed in the expected place; no startup shortcut made.'
    exit 1
}
$s = (New-Object -ComObject WScript.Shell).CreateShortcut($lnk)
$s.TargetPath = $pyw
$s.Arguments = "`"$agent`""
$s.WorkingDirectory = $app
$s.Description = 'Phone Remote: lets your phone control this laptop'
$s.Save()
exit 0
