param([switch]$NoBrowser)
$ErrorActionPreference = 'Stop'
$appRoot = $PSScriptRoot
$appUrl = 'http://127.0.0.1:8502'
function Test-AppReady {
    try {
        $response = Invoke-WebRequest -UseBasicParsing -Uri "$appUrl/_stcore/health" -TimeoutSec 2
        return ($response.StatusCode -eq 200 -and $response.Content.Trim() -eq 'ok')
    } catch { return $false }
}
if (-not (Test-AppReady)) {
    $logDir = Join-Path $appRoot 'logs'
    New-Item -ItemType Directory -Force -Path $logDir | Out-Null
    $process = Start-Process -FilePath (Join-Path $appRoot '.venv\Scripts\python.exe') -ArgumentList @('-m', 'streamlit', 'run', 'app.py', '--server.port', '8502', '--server.address', '127.0.0.1', '--server.headless', 'true', '--browser.gatherUsageStats', 'false') -WorkingDirectory $appRoot -WindowStyle Hidden -RedirectStandardOutput (Join-Path $logDir 'server.log') -RedirectStandardError (Join-Path $logDir 'server-error.log') -PassThru
    $ready = $false
    for ($attempt = 0; $attempt -lt 30; $attempt++) {
        Start-Sleep -Milliseconds 500
        if (Test-AppReady) { $ready = $true; break }
        if ($process.HasExited) { break }
    }
    if (-not $ready) { throw "EnglishDomain Finder could not start. See $logDir\server-error.log" }
}
if (-not $NoBrowser) { Start-Process $appUrl }
Write-Output "EnglishDomain Finder is running at $appUrl"
