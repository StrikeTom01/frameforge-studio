param([switch]$FullBrowser)
$ErrorActionPreference = 'Stop'
$taskRoot = Split-Path -Parent $PSScriptRoot
Set-Location $taskRoot
$taskPython = Join-Path $taskRoot '.venv\Scripts\python.exe'
if (-not (Test-Path $taskPython)) { throw 'Create .venv and install backend/requirements-dev.txt first.' }
function Invoke-Checked([string]$Exe, [string[]]$Arguments) {
    & $Exe @Arguments
    if ($LASTEXITCODE -ne 0) { throw "Check failed: $Exe $($Arguments -join ' ')" }
}
Invoke-Checked $taskPython @('-m','pytest','backend/tests','tests','tools/test_qa_canvas_server.py','-q','--tb=short')
Push-Location (Join-Path $taskRoot 'frontend')
try {
    Invoke-Checked 'npm.cmd' @('run','typecheck')
    Invoke-Checked 'npm.cmd' @('run','build')
    $unitFiles = @(Get-ChildItem 'tests' -File | Where-Object { $_.Name -match '\.test\.(cjs|mjs)$' } | ForEach-Object { $_.FullName })
    Invoke-Checked 'node' (@('--test') + $unitFiles)
    $env:FRAMEFORGE_QA_PYTHON = $taskPython
    $env:EXPORT_QA_PYTHON = $taskPython
    $configs = @('playwright.quick.config.ts','tests/production.playwright.config.ts','src/features/exports/qa.playwright.config.mjs')
    if ($FullBrowser) { $configs += @('playwright.canvas.config.ts','playwright.dag.config.ts','playwright.dag-execution.config.ts','playwright.image.config.ts','playwright.canvas-vertical.config.ts') }
    foreach ($config in $configs) {
        Invoke-Checked 'node' @('node_modules/@playwright/test/cli.js','test','--config',$config)
    }
} finally { Pop-Location }
Write-Host 'All selected checks passed. Browser providers were offline fixtures, not paid model inference.' -ForegroundColor Green
