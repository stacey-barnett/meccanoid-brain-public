# Read-only status from my-windows-pc. Pi units are user units (systemctl --user).
$pi = if ($env:PI_HOST) { $env:PI_HOST } else { "meccy-pi.local" }
$mac = if ($env:MAC_HOST) { $env:MAC_HOST } else { "meccy-mac.local" }
function Port($h, $p) {
    if (Test-NetConnection $h -Port $p -InformationLevel Quiet -WarningAction SilentlyContinue) { "open" } else { "closed" }
}
function Http($url) {
    $code = & curl.exe -s -o NUL -m 3 -w "%{http_code}" $url 2>$null
    if (-not $code) { "err" } else { $code }
}
"pi ssh :22 $(Port $pi 22) | pi stream :8770 $(Port $pi 8770) | pi safety :8780 $(Port $pi 8780)"
"mac depth :8790 $(Port $mac 8790) | brain :8775 $(Port $mac 8775) | v1 :8765 $(Port $mac 8765) | v1 :8766 $(Port $mac 8766)"
"http mac :8765/health $(Http "http://${mac}:8765/health") | :8775/settings $(Http "http://${mac}:8775/settings") | :8790/floor_hint $(Http "http://${mac}:8790/floor_hint")"
$units = & ssh -o BatchMode=yes -o ConnectTimeout=8 pi5 'export XDG_RUNTIME_DIR=/run/user/$(id -u); systemctl --user is-active motion-safety meccanoid-explorer meccanoid-cam' 2>&1
if (-not $units) { "pi units: unreachable" } else { "pi units (systemctl --user is-active): $($units -join ', ')" }
