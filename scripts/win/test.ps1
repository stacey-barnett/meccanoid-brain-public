# Dry checks. No motion. Unit tests run locally. Pi compile is read-only over ssh.
$ErrorActionPreference = "Continue"
$repo = (Resolve-Path (Join-Path $PSScriptRoot "..\..")).Path
$python = $null
foreach ($name in @("python", "python3")) {
    $cmd = Get-Command $name -ErrorAction SilentlyContinue
    if ($cmd) { $python = $cmd.Source; break }
}
if (-not $python) {
    $venv = "$env:USERPROFILE\meccanoid\ha-config\.venv\Scripts\python.exe"
    if (Test-Path $venv) { $python = $venv }
}
$local = 1
if (-not $python) { "local tests: python not found"; $local = 1 } else {
    & $python -m unittest discover -s (Join-Path $repo "tests") -p "test_deploy_plan.py"
    $plan = $LASTEXITCODE
    & $python -m unittest discover -s (Join-Path $repo "tests") -p "test_map_card.py"
    $map = $LASTEXITCODE
    & $python -m unittest discover -s (Join-Path $repo "tests") -p "test_audio_select.py"
    if ($LASTEXITCODE -ne 0) { $map = 1 }
    if ($plan -eq 0 -and $map -eq 0) { "local tests: PASS"; $local = 0 } else { "local tests: FAIL"; $local = 1 }
}
$remote = & ssh -o BatchMode=yes -o ConnectTimeout=8 pi5 'cd ~/safety && for f in *.py; do python3 -m py_compile "$f" || echo FAIL "$f"; done; echo pi-compile-done' 2>&1
if ($LASTEXITCODE -ne 0) { "pi: unreachable"; $pi = 1 } else {
    ($remote | Select-String "FAIL|done") -join "; "
    $pi = 0
    if ($remote -match "FAIL") { $pi = 1 }
}
if ($local -ne 0 -or $pi -ne 0) { exit 1 }
exit 0
