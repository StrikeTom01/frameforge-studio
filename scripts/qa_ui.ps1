$ErrorActionPreference = 'Stop'
$base = 'http://127.0.0.1:8765'

function Assert-True([bool]$condition, [string]$message) {
  if (-not $condition) { throw "QA FAILED: $message" }
  Write-Host "QA PASS: $message"
}

$page = Invoke-WebRequest -UseBasicParsing "$base/"
Assert-True ($page.StatusCode -eq 200) 'home returns 200'
$assetPaths = [regex]::Matches($page.Content, '/static/assets/[^"'']+') | ForEach-Object Value | Select-Object -Unique
Assert-True ($assetPaths.Count -ge 2) 'home references built JS and CSS'

$bundle = ($assetPaths | ForEach-Object { (Invoke-WebRequest -UseBasicParsing "$base$_").Content }) -join "`n"
Assert-True ($bundle.Contains('reference-home')) 'bundle contains reference home marker'
Assert-True ($bundle.Contains('reference-rail')) 'bundle contains model rail'
Assert-True ($bundle.Contains('reference-dock')) 'bundle contains generation dock'
Assert-True ($bundle.Contains('image_asset_ids') -and $bundle.Contains('video_asset_ids') -and $bundle.Contains('audio_asset_ids')) 'bundle submits project reference asset IDs'
Assert-True ($bundle.Contains('minimax-h3') -and $bundle.Contains('reference-models')) 'bundle includes the supported H3 model'
Assert-True ($bundle.Contains('text-to-video') -and $bundle.Contains('first-frame') -and $bundle.Contains('first-last') -and $bundle.Contains('reference')) 'bundle includes supported H3 modes'
Assert-True ($bundle.Contains('reference-picker') -and $bundle.Contains('768p')) 'bundle includes project material picker and H3 parameters'
Assert-True (-not $bundle.Contains('/providers/minimax/connection')) 'customer bundle does not invoke retired credential endpoint'
Assert-True (-not $bundle.Contains('FRAMEFORGE_MINIMAX_API_KEY')) 'backend credential variable is absent from customer bundle'
Assert-True ($bundle.Contains('assistant-panel') -and $bundle.Contains('/assist/drafts')) 'intelligent assistant and draft API are in the served bundle'
Assert-True ($bundle.Contains('/assist/models') -and $bundle.Contains('/assist/requests/')) 'model catalog and original request recovery are wired'
Assert-True ($bundle.Contains('/quick-projects') -and $bundle.Contains('confirm_content')) 'single-shot creation includes human content confirmation'
Assert-True ($bundle.Contains('creative-documents') -and $bundle.Contains('video-version-list')) 'production notes and video versions are included'

$health = (Invoke-WebRequest -UseBasicParsing "$base/api/health").Content | ConvertFrom-Json
Assert-True ($health.frontend -eq 'react-vite') 'health confirms React hosting'
$capabilities = Invoke-RestMethod "$base/api/providers/capabilities"
$model = @($capabilities.providers | Where-Object name -eq 'minimax-h3')
Assert-True ($model.Count -eq 1) 'capabilities include exactly one H3 adapter'
Assert-True ($health.ai_video_enabled -eq $model[0].enabled) 'health and model availability agree'
Assert-True ($health.paid_confirmation_required -eq $true) 'real generation requires per-order confirmation'
$assistant = Invoke-RestMethod "$base/api/assist/models"
Assert-True (@($assistant.models | Where-Object id -eq 'local-mock').Count -eq 1) 'catalog always identifies the local Mock separately'
Assert-True (@($assistant.models | Where-Object id -eq $assistant.default_model_id).Count -eq 1) 'assistant default resolves to a listed model'

Write-Output 'HTTP/BUNDLE SMOKE: PASS (not browser interaction or real generation acceptance)'
