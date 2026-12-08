param([switch]$IncludeCore)

$ErrorActionPreference = 'Stop'
$ProjectRoot = Split-Path -Parent $MyInvocation.MyCommand.Path
Set-Location $ProjectRoot

$Python = Join-Path $ProjectRoot '.venv\Scripts\python.exe'
if (-not (Test-Path $Python)) {
  python -m venv (Join-Path $ProjectRoot '.venv')
}
& $Python -m pip install -r requirements.txt
$Staging = Join-Path $ProjectRoot 'build-stage'
if (Test-Path $Staging) { Remove-Item $Staging -Recurse -Force }
& $Python -m PyInstaller --noconfirm --clean --onedir --windowed --distpath $Staging `
  --name 'MihomoInstanceManager' `
  --icon 'assets\app.ico' `
  --collect-all yaml `
  --collect-all webview `
  --collect-all clr_loader `
  --collect-all pythonnet `
  --collect-all pystray `
  --collect-all PIL `
  --hidden-import webview.platforms.edgechromium `
  --hidden-import webview.platforms.winforms `
  --add-data 'ui-preview.html;.' `
  --add-data 'assets;assets' `
  app.pyw

if ($LASTEXITCODE -ne 0) { throw 'Build failed; existing app and data remain unchanged.' }
$Target = Join-Path $ProjectRoot 'dist\MihomoInstanceManager'
$Built = Join-Path $Staging 'MihomoInstanceManager'
if ($IncludeCore) {
  $Core = Join-Path $Target 'data\core\mihomo.exe'
  if (-not (Test-Path $Core)) {
    throw 'No portable core found under dist/MihomoInstanceManager/data/core; existing app data remains unchanged.'
  }
}
New-Item -ItemType Directory -Force -Path $Target | Out-Null
$Running = Get-CimInstance Win32_Process -Filter "Name = 'MihomoInstanceManager.exe'" |
  Where-Object { $_.ExecutablePath -like "$Target*" }
if ($Running) {
  $ids = ($Running | ForEach-Object { $_.ProcessId }) -join ','
  throw "App is running (PID $ids). Close it before building to avoid a half-updated install."
}
$ExistingExe = Join-Path $Target 'MihomoInstanceManager.exe'
if (Test-Path $ExistingExe) {
  Copy-Item $ExistingExe (Join-Path $Target 'MihomoInstanceManager.exe.bak') -Force
}
Copy-Item (Join-Path $Built 'MihomoInstanceManager.exe') $ExistingExe -Force
$Internal = Join-Path $Target '_internal'
if (Test-Path $Internal) { Remove-Item $Internal -Recurse -Force }
Copy-Item (Join-Path $Built '_internal') $Internal -Recurse -Force
if ($IncludeCore) {
  Write-Host 'Portable core is already in data/core; it is retained without replacement.'
}
Remove-Item $Staging -Recurse -Force

Write-Host "Built: $ProjectRoot\dist\MihomoInstanceManager\MihomoInstanceManager.exe"
