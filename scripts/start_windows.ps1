param([switch]$Rebuild)
$ErrorActionPreference = "Stop"
$root = Split-Path -Parent $PSScriptRoot
Set-Location $root
$python = ".\.venv\Scripts\python.exe"

if (-not (Test-Path $python)) {
    if (Get-Command py -ErrorAction SilentlyContinue) { py -m venv .venv }
    elseif (Get-Command python -ErrorAction SilentlyContinue) { python -m venv .venv }
    else { throw "Python 3.11+ is required." }
}

& $python -c "import fastapi,uvicorn,multipart,dotenv,httpx,imageio_ffmpeg,langgraph,PIL; from langgraph.checkpoint.sqlite.aio import AsyncSqliteSaver; from importlib.metadata import version; assert version('aiosqlite') == '0.21.0'; assert version('langgraph-checkpoint-sqlite') == '3.0.1'; assert version('langgraph-checkpoint') == '3.0.1'"
if ($LASTEXITCODE -ne 0) {
    & $python -m pip install -r backend\requirements.txt
    if ($LASTEXITCODE -ne 0) { throw "Backend dependency installation failed." }
}

$needsBuild = $Rebuild -or (-not (Test-Path ".\frontend\dist\index.html"))
if (-not $needsBuild) {
    $builtAt = (Get-Item ".\frontend\dist\index.html").LastWriteTimeUtc
    $inputs = @(Get-ChildItem ".\frontend\src" -Recurse -File)
    $inputs += @(Get-ChildItem ".\frontend" -File | Where-Object { $_.Extension -in '.css', '.html', '.json', '.ts' })
    $needsBuild = @($inputs | Where-Object { $_.LastWriteTimeUtc -gt $builtAt }).Count -gt 0
}
if ((Test-Path ".\frontend\package.json") -and $needsBuild) {
    if (-not (Get-Command npm -ErrorAction SilentlyContinue)) { throw "Node.js 20+ and npm are required." }
    Push-Location ".\frontend"
    try {
        npm ci
        if ($LASTEXITCODE -ne 0) { throw "Frontend dependency installation failed." }
        npm run build
        if ($LASTEXITCODE -ne 0) { throw "Frontend build failed." }
    } finally { Pop-Location }
}

Write-Host "FrameForge Studio: http://127.0.0.1:8765" -ForegroundColor Green
Write-Host "Stop with Ctrl+C" -ForegroundColor Yellow
& $python -m uvicorn backend.app.main:app --host 127.0.0.1 --port 8765
