# HC HeadBridge client — drop a cmd.json into the game's bridge out folder and wait for the PNGs.
# Usage:
#   powershell -File headbridge-client.ps1 -CmdJson .\cmd.sample.json
#   powershell -File headbridge-client.ps1 -Inline '[{"head":"hanabi","preset":"front","out":"x.png"}]'
param(
    [string]$CmdJson,
    [string]$Inline,
    [string]$OutDir = 'D:\game_copy\HC\BepInEx\plugins\HeadBridge_out',
    [int]$TimeoutSec = 180
)
$dst = Join-Path $OutDir 'cmd.json'
if (-not (Test-Path $OutDir)) { New-Item -ItemType Directory -Force -Path $OutDir | Out-Null }

if ($Inline) { Set-Content -Path $dst -Value $Inline -Encoding UTF8 }
elseif ($CmdJson) { Copy-Item $CmdJson $dst -Force }
else { Write-Error 'pass -CmdJson <file> or -Inline <json>'; exit 2 }

# expected outputs = every "out" field in the json
$json = Get-Content $dst -Raw
$outNames = ([regex]::Matches($json, '"out"\s*:\s*"([^"]+)"') | ForEach-Object { $_.Groups[1].Value })
Write-Output ("queued " + $outNames.Count + " shots; watching " + $OutDir)

$sw = [Diagnostics.Stopwatch]::StartNew()
while ($sw.Elapsed.TotalSeconds -lt $TimeoutSec) {
    $missing = @($outNames | Where-Object { -not (Test-Path (Join-Path $OutDir $_)) })
    if ($missing.Count -eq 0) { Write-Output 'ALL SHOTS PRESENT'; break }
    Start-Sleep 2
}
foreach ($n in $outNames) {
    $p = Join-Path $OutDir $n
    if (Test-Path $p) { Write-Output ($n + ' ' + (Get-Item $p).Length + 'B') } else { Write-Output ($n + ' MISSING') }
}
Write-Output '--- tail bridge.log ---'
$log = Join-Path $OutDir 'bridge.log'
if (Test-Path $log) { Get-Content $log -Tail 12 }
