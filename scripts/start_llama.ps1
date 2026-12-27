[CmdletBinding()]
param(
    [string]$Models = $env:LENA_MODELS,
    [string]$Server = $env:LENA_LLAMA_SERVER,
    [string]$Model = 'MiMo-V2.6-Distill-Qwen-9B-Q6_K.gguf',
    [string]$Projector = $env:LENA_MMPROJ,
    [ValidateRange(1,65535)][int]$Port = 8080,
    [switch]$PassThru
)
$ErrorActionPreference = 'Stop'
$env:PYTHONUTF8 = '1'
if (!$Models) { $Models = Join-Path (Split-Path $PSScriptRoot) 'Models' }
if (!$Server) {
    $exe = Get-Command llama-server.exe -ErrorAction SilentlyContinue
    if ($exe) { $Server = $exe.Source }
    else { $Server = Join-Path ([IO.Path]::GetPathRoot($PSScriptRoot)) 'Tools\llama.cpp\llama-server.exe' }
}
$explicitProjector = [bool]$env:LENA_MMPROJ -or $PSBoundParameters.ContainsKey('Projector')
if (!$Projector) { $Projector = 'mmproj-' + [IO.Path]::GetFileName($Model) }
function Resolve-LenaWeight([string]$File) {
    if (![IO.Path]::IsPathRooted($File)) { $File = Join-Path $Models $File }
    return (Get-Item -LiteralPath $File -ErrorAction Stop).FullName
}
$Model = Resolve-LenaWeight $Model
$useProjector = $false
$projectorPath = if ([IO.Path]::IsPathRooted($Projector)) { $Projector } else { Join-Path $Models $Projector }
if ($explicitProjector -or (Test-Path -LiteralPath $projectorPath)) {
    $Projector = Resolve-LenaWeight $Projector
    $useProjector = $true
}
$url = "http://127.0.0.1:$Port"
$client = New-Object Net.Sockets.TcpClient
try {
    if ($client.ConnectAsync('127.0.0.1',$Port).Wait(1500) -and $client.Connected) {
        throw "Port $Port is already occupied."
    }
} catch [AggregateException] {
    # A refused connection is expected before launch.
} finally { $client.Dispose() }

# Start-Process joins arguments into a Windows command line, including on PS 5.1.
$arguments = @('-m', ('"' + $Model + '"'))
if ($useProjector) { $arguments += @('--mmproj', ('"' + $Projector + '"')) }
$arguments += @(
    '--alias lena-brain --host 127.0.0.1 --port', $Port,
    '-ngl 99 -fa on -c 16384 --cache-type-k q8_0 --cache-type-v q8_0',
    # Build 13171 disables cache-reuse with mmproj. Standard prompt caching stays on.
    '--parallel 1 --jinja -b 2048 -ub 512 --reasoning off'
)
$log = Join-Path ([IO.Path]::GetTempPath()) ("lena-server-" + [guid]::NewGuid() + ".log")
$process = Start-Process -FilePath $Server -ArgumentList $arguments -PassThru -WindowStyle Hidden -RedirectStandardError $log -RedirectStandardOutput "$log.stdout"
try {
    $deadline = [DateTime]::UtcNow.AddMinutes(3)
    do {
        if ($process.HasExited) { throw "llama-server exited. See $log" }
        if ([DateTime]::UtcNow -gt $deadline) { throw "Startup timed out. See $log" }
        Start-Sleep -Milliseconds 500
        try { $health = Invoke-RestMethod "$url/health" -TimeoutSec 2 }
        catch { continue }
    } until ($health.status -eq 'ok')
    $props = Invoke-RestMethod "$url/props" -TimeoutSec 5
    Write-Host "$Model (lena-brain) context $($props.default_generation_settings.n_ctx) PID $($process.Id) log $log"
    if (Get-Command nvidia-smi.exe -ErrorAction SilentlyContinue) {
        & nvidia-smi.exe --query-gpu=name,memory.used,memory.total --format=csv | Out-Host
    } else { Write-Host 'VRAM unavailable (nvidia-smi missing)' }
    if ($PassThru) { $process }
} catch {
    if (!$process.HasExited) { $process.Kill() }
    throw
}
