# Register notify-claw to start hidden at login (current user).
# Writes a small launcher .vbs into the user's Startup folder pointing at this project.
$ErrorActionPreference = 'Stop'
$proj    = $PSScriptRoot
$startup = [Environment]::GetFolderPath('Startup')
$dst     = Join-Path $startup 'notify-claw.vbs'
$pythonw = Join-Path $proj '.venv\Scripts\pythonw.exe'
$script  = Join-Path $proj 'forwarder.py'

if (-not (Test-Path $pythonw)) {
  Write-Warning "pythonw.exe not found at $pythonw - create the venv first (see README)."
}

$vbs = @"
Set sh = CreateObject("WScript.Shell")
sh.CurrentDirectory = "$proj"
sh.Run """$pythonw"" ""$script""", 0, False
"@

Set-Content -LiteralPath $dst -Value $vbs -Encoding ASCII
Write-Host "Installed autostart -> $dst"
Write-Host "It launches: $pythonw $script (hidden) on login."
