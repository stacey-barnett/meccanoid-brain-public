# One command from my-windows-pc. Pulls main and installs the changed Pi, Mac, and HA files.
# Bytes come from git show (LF), not this CRLF checkout.
#   powershell -NoProfile -ExecutionPolicy Bypass -File %USERPROFILE%\meccanoid\repo\scripts\win\deploy.ps1
#   ... deploy.ps1 --dry-run
#   ... deploy.ps1 rollback
$ErrorActionPreference = "Continue"
$repo = (Resolve-Path (Join-Path $PSScriptRoot "..\..")).Path
$env:MECC_REPO = $repo
$env:MECC_HOST = "win"
if (-not $env:MECCANOID_CONFIG_DIR) { $env:MECCANOID_CONFIG_DIR = "$env:USERPROFILE\meccanoid\ha-config" }
$python = $null
foreach ($candidate in @(
    $env:MECC_HA_PYTHON,
    "$env:USERPROFILE\meccanoid\ha-config\.venv\Scripts\python.exe",
    (Join-Path $env:USERPROFILE "meccanoid\ha-config\.venv\Scripts\python.exe")
)) {
    if ($candidate -and (Test-Path $candidate)) { $python = $candidate; break }
}
if (-not $python) {
    foreach ($name in @("python", "python3")) {
        $cmd = Get-Command $name -ErrorAction SilentlyContinue
        if ($cmd) { $python = $cmd.Source; break }
    }
}
if (-not $python) { Write-Host "python not found"; exit 1 }
& $python (Join-Path $PSScriptRoot "..\deploy.py") @args
if ($null -eq $LASTEXITCODE) { exit 1 }
exit $LASTEXITCODE
