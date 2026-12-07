$ErrorActionPreference = 'Stop'
$ProjectRoot = Split-Path -Parent $MyInvocation.MyCommand.Path
Set-Location $ProjectRoot

$Python = Join-Path $ProjectRoot '.venv\Scripts\python.exe'
if (-not (Test-Path $Python)) {
  python -m venv (Join-Path $ProjectRoot '.venv')
}
& $Python -m pip install -r requirements.txt
& $Python -m PyInstaller --noconfirm --clean --onefile --windowed `
  --name 'MihomoInstanceManager' `
  --collect-all yaml `
  app.pyw

Write-Host "已生成：$ProjectRoot\dist\MihomoInstanceManager.exe"
