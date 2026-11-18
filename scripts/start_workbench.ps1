param([switch]$NoBrowser)
$ErrorActionPreference = 'Stop'
$project = Split-Path -Parent $PSScriptRoot
Set-Location -LiteralPath $project
$url = 'http://127.0.0.1:8193'
$gate = New-Object System.Threading.Mutex($false, 'Local\ResumeAgent8193Launcher')
$locked = $false
try {
    $locked = $gate.WaitOne(0)
    if (!$locked) { throw 'Another launcher is starting the application. Wait a moment and try again.' }
    function Test-Workbench {
        try {
            $healthResponse = Invoke-WebRequest -UseBasicParsing "$url/health" -TimeoutSec 3
            $health = [System.Text.Encoding]::UTF8.GetString($healthResponse.RawContentStream.ToArray()) | ConvertFrom-Json
            $status = Invoke-RestMethod "$url/api/status" -TimeoutSec 3
            return ($health.app -eq '简历分析 Agent' -and $status.status -eq 'ok')
        } catch { return $false }
    }
    if (!(Test-Workbench)) {
        $port = Get-NetTCPConnection -LocalPort 8193 -State Listen -ErrorAction SilentlyContinue
        if ($port) { throw 'Port 8193 is occupied or the database is unavailable. Check the project logs before retrying.' }
        $candidates = @(
            (Join-Path $project '.venv\Scripts\python.exe'),
            (Join-Path (Split-Path -Parent $project) '.venvs\hopewise-m1\Scripts\python.exe')
        )
        $python = $candidates | Where-Object { Test-Path -LiteralPath $_ } | Select-Object -First 1
        if (!$python) { throw 'Python environment missing. Follow README.zh-CN.md to install dependencies first.' }
        $root = Join-Path $project 'cache\local-service'
        New-Item -ItemType Directory -Path $root -Force | Out-Null
        Start-Process -FilePath $python -ArgumentList @('-B','-m','scripts.run_local') -WorkingDirectory $project -WindowStyle Hidden -RedirectStandardOutput (Join-Path $root 'launcher-stdout.log') -RedirectStandardError (Join-Path $root 'launcher-stderr.log') | Out-Null
        $ready = $false
        for ($attempt = 0; $attempt -lt 45; $attempt++) {
            if (Test-Workbench) { $ready = $true; break }
            Start-Sleep -Milliseconds 1000
        }
        if (!$ready) { throw "Startup did not finish. Check $root\launcher-stderr.log" }
    }
    if (!$NoBrowser) { Start-Process $url }
    Write-Host "Ready: $url" -ForegroundColor Green
} catch {
    Write-Host $_.Exception.Message -ForegroundColor Red
    exit 1
} finally {
    if ($locked) { $gate.ReleaseMutex() }
    $gate.Dispose()
}
