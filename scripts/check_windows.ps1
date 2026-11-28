$ErrorActionPreference = 'Continue'
Write-Host '=== FrameForge Windows Environment Check ===' -ForegroundColor Cyan
Write-Host 'Python launcher:'
py --version
Write-Host 'Node.js:'
node --version
Write-Host 'npm:'
npm --version
Write-Host 'Git:'
git --version
Write-Host 'Root README:'
if (Test-Path '.\README.md') { Write-Host 'README.md present' } else { Write-Warning 'Run from project root.' }
Write-Host 'Backend tests (if dependencies installed):'
if (Test-Path '.\.venv\Scripts\python.exe') {
  & '.\.venv\Scripts\python.exe' -m pytest backend\tests -q
} else {
  Write-Host 'No .venv yet; see handoff/06_RUN_AND_HANDOVER.md'
}
Write-Host 'Frontend build (if dependencies are installed):'
if (Test-Path '.\frontend\package.json') {
  Push-Location '.\frontend'
  if (Test-Path '.\node_modules\typescript\bin\tsc') { npm run typecheck } else { Write-Host 'Frontend dependencies are not installed; run npm install.' }
  Pop-Location
}
