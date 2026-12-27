[CmdletBinding()]
param(
    [switch]$Restart,
    [int]$WaitForPid,
    [switch]$Hidden,
    [switch]$UI,
    [ValidateSet('voice','text')][string]$Mode = 'voice'
)
$ErrorActionPreference = 'Stop'
$env:PYTHONUTF8 = '1'
$root = Split-Path $PSScriptRoot
$python = Join-Path $root 'backend\.venv\Scripts\python.exe'
if (!(Test-Path -LiteralPath $python)) { throw 'Create backend\.venv first (see README).' }
if ($Hidden -and $Mode -eq 'text') { throw 'Text mode requires a console.' }
if ($WaitForPid -and (Get-Process -Id $WaitForPid -ErrorAction SilentlyContinue)) {
    Wait-Process -Id $WaitForPid -Timeout 60 -ErrorAction SilentlyContinue
}
$options = @('scripts/supervise.py','--mode',$Mode)
if ($Restart) { $options += '--restart' }
if ($UI) { $options += '--ui' }
if ($Hidden) {
    Start-Process -FilePath (Join-Path $root 'backend\.venv\Scripts\pythonw.exe') -ArgumentList $options -WorkingDirectory $root -WindowStyle Hidden
} else {
    Push-Location $root
    try { & $python @options; if ($LASTEXITCODE) { throw "Supervisor exited $LASTEXITCODE" } }
    finally { Pop-Location }
}
