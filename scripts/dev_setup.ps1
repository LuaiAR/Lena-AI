#Requires -Version 7.0
[CmdletBinding()]
param([switch]$Test)
$ErrorActionPreference = 'Stop'
$root = Split-Path $PSScriptRoot
function Invoke-LenaBuildStep([string]$Program, [string[]]$Arguments) {
    & $Program @Arguments
    if ($LASTEXITCODE -ne 0) { throw "$Program failed with exit code $LASTEXITCODE" }
}
Push-Location $root
try {
    foreach ($program in 'git','npm.cmd','node') { Get-Command $program -ErrorAction Stop | Out-Null }
    $py = Join-Path $root 'backend\.venv\Scripts\python.exe'
    if (!(Test-Path -LiteralPath $py)) {
        Invoke-LenaBuildStep 'py' @('-3.11','-m','venv','backend/.venv')
    }
    Invoke-LenaBuildStep $py @('-c','import sys; assert sys.version_info[:2] == (3,11), "Use Python 3.11"')
    Invoke-LenaBuildStep $py @('-m','pip','install','-r','backend/requirements.txt','-r','backend/requirements-dev.txt')
    Invoke-LenaBuildStep 'npm.cmd' @('--prefix','frontend','ci')
    Invoke-LenaBuildStep 'npm.cmd' @('--prefix','frontend','run','build')
    if ($Test) {
        Invoke-LenaBuildStep $py @('-m','pytest','backend/tests','-m','not audio and not llama','-q')
    }
    Write-Host 'Developer environment ready. See README.md for optional models and native builds.'
} finally {
    Pop-Location
}
