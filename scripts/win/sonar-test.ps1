# Watch live sonar from the Pi. The wheels do not move, and Explore does not have to be running.
#
# Usage (from my-windows-pc, in this repo):
#   $env:SAFETY_BEARER_TOKEN = "<the Pi motion-safety token>"
#   powershell -File scripts\win\sonar-test.ps1
#   powershell -File scripts\win\sonar-test.ps1 -Pi meccy-pi.local -Seconds 60
#
# -Seconds is how long to watch (default 300, max 600). The script renews that
# watch so the poller stays on, then turns it off when the time is up or you
# press Ctrl+C.
#
# CLOSE is under 45 cm (explorer turn, EXPLORE_TURN_CM). BACKUP is under 20 cm
# (explorer backup, EXPLORE_BACK_CM). A missing reading, or one older than
# 800 ms, prints NO READING. The bar is 0 to 200 cm.
param(
    [string]$Pi = $(if ($env:PI_HOST) { $env:PI_HOST } else { "meccy-pi.local" }),
    [int]$Seconds = 300,
    [string]$Token = $env:SAFETY_BEARER_TOKEN
)

$ErrorActionPreference = "Stop"
$TurnCm = 45
$BackupCm = 20
$StaleMs = 800
if ($Seconds -lt 1) { $Seconds = 1 }
if ($Seconds -gt 600) { $Seconds = 600 }
if (-not $Token) {
    Write-Host "Set SAFETY_BEARER_TOKEN (or -Token) to the Pi motion-safety token. The wheels are not touched."
    exit 1
}

$base = "http://${Pi}:8780"
$headers = @{ Authorization = "Bearer $Token" }
function Set-Watch([int]$n) {
    $body = @{ seconds = $n } | ConvertTo-Json -Compress
    Invoke-RestMethod -Method Post -Uri "$base/sonar_watch" -Headers $headers -ContentType "application/json" -Body $body -TimeoutSec 3 | Out-Null
}
function Show-Bar([double]$cm) {
    $n = [Math]::Min(200, [Math]::Max(0, $cm))
    $marks = [Math]::Round($n / 200 * 40)
    return ("#" * $marks).PadRight(40, ".")
}

$end = (Get-Date).AddSeconds($Seconds)
$nextRenew = (Get-Date).AddSeconds(30)
try {
    Set-Watch $Seconds
    Write-Host "sonar watch on for $Seconds s at $Pi. Ctrl+C turns it off. Wheels stay still."
    while ((Get-Date) -lt $end) {
        if ((Get-Date) -ge $nextRenew) {
            $left = [Math]::Ceiling(($end - (Get-Date)).TotalSeconds)
            if ($left -lt 1) { $left = 1 }
            if ($left -gt 600) { $left = 600 }
            Set-Watch $left
            $nextRenew = (Get-Date).AddSeconds(30)
        }
        try {
            $s = Invoke-RestMethod -Method Get -Uri "$base/state" -TimeoutSec 2
        } catch {
            Write-Host ("{0:HH:mm:ss}  NO READING  (Pi did not answer)" -f (Get-Date))
            Start-Sleep -Milliseconds 200
            continue
        }
        $cm = $s.sonar_cm
        $age = $s.sonar_age_ms
        $label = ""
        $fresh = ($null -ne $cm) -and ($null -ne $age) -and ($age -le $StaleMs)
        if (-not $fresh) { $label = "NO READING" }
        elseif ($cm -lt $BackupCm) { $label = "BACKUP" }
        elseif ($cm -lt $TurnCm) { $label = "CLOSE" }
        $bar = if ($fresh) { Show-Bar $cm } else { ("." * 40) }
        $cmText = if ($fresh) { "{0,4} cm" -f [int]$cm } else { "   --" }
        $ageText = if ($null -ne $age) { "{0,5} ms" -f [int]$age } else { "    --" }
        $wheels = ""
        if ($s.drive_sent -and (($s.drive_sent[0] -ne 0) -or ($s.drive_sent[1] -ne 0))) {
            $wheels = "  WHEELS $($s.drive_sent[0]) $($s.drive_sent[1])"
        }
        Write-Host ("{0:HH:mm:ss}  {1}  age {2}  {3}  {4}{5}" -f (Get-Date), $cmText, $ageText, $bar, $label, $wheels)
        Start-Sleep -Milliseconds 200
    }
} finally {
    try {
        Set-Watch 0
        Write-Host "sonar watch off"
    } catch {
        Write-Host "could not turn sonar watch off: $($_.Exception.Message)"
    }
}
