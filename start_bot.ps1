<#
One-click start for the TradingView webhook bot: receiver + Cloudflare tunnel,
both restarted automatically if they stop. Prints the webhook URL to paste
into the TradingView alert.

  .\start_bot.bat                                  (dry run, $100k limits)
  powershell -File start_bot.ps1 -Execute ftmo -AccountSize 100000 -News "07:30:3"
  start_bot.bat -Execute mt5 -AccountSize 100000 -Mt5Symbols "MNQ=NDX100" -DailyLossPct 5 -TotalLossPct 10
                                                   (any MT5 prop firm / broker, e.g. FundedNext:
                                                    uses the logged-in terminal, no password here)
  powershell -File start_bot.ps1 -NoTunnel         (local only, for testing)
  start_bot.bat -Sessions ny_rth                   (only accept alerts 08:30-15:00 CT)

Secret: $env:TV_WEBHOOK_SECRET if set, else the one saved in
%USERPROFILE%\.orderflow_webhook_secret (created on first run). Paste it into
the L2 script's "Webhook secret" input. FTMO credentials: set FTMO_LOGIN /
FTMO_PASSWORD / FTMO_SERVER before choosing -Execute ftmo.

The quick-tunnel URL changes every time the tunnel restarts: update the
TradingView alert when the printed URL changes (a named Cloudflare tunnel
with your own domain gives a permanent URL).
Logs: logs\webhook.log, logs\tunnel.log, logs\webhook_url.txt. Ctrl+C stops everything.
#>
param(
    [ValidateSet("dryrun", "ftmo", "mt5", "ibkr")] [string]$Execute = "dryrun",
    [double]$AccountSize = 100000,
    [int]$Port = 8080,
    [string[]]$News = @(),
    [string]$Sessions = "",          # e.g. "ny_rth" or "london,newyork" (empty = accept all)
    [string]$Mt5Path = "",           # terminal64.exe when several MT5s are installed
    [string]$Mt5Symbols = "",        # e.g. "MNQ=NDX100" (py mt5_check.py lists the names)
    [double]$RiskUsd = 300,          # $ lost if the stop is hit
    [double]$DailyLossPct = 5,
    [double]$TotalLossPct = 10,
    [switch]$NoTunnel
)
$ErrorActionPreference = "Stop"
Set-Location -Path $PSScriptRoot
New-Item -ItemType Directory -Force -Path logs | Out-Null

# ---- secret
$secretFile = Join-Path $env:USERPROFILE ".orderflow_webhook_secret"
if (-not $env:TV_WEBHOOK_SECRET) {
    if (-not (Test-Path $secretFile)) {
        $bytes = New-Object byte[] 24
        [System.Security.Cryptography.RandomNumberGenerator]::Create().GetBytes($bytes)
        $s = [Convert]::ToBase64String($bytes).Replace("+", "-").Replace("/", "_").TrimEnd("=")
        Set-Content -Path $secretFile -Value $s -Encoding ascii
        Write-Host "created a new webhook secret in $secretFile"
    }
    $env:TV_WEBHOOK_SECRET = (Get-Content $secretFile -Raw).Trim()
}

# ---- tunnel availability
$cloudflared = (Get-Command cloudflared -ErrorAction SilentlyContinue).Source
if (-not $NoTunnel -and -not $cloudflared) {
    Write-Host "cloudflared is not installed. Install it once with:" -ForegroundColor Yellow
    Write-Host "    winget install --id Cloudflare.cloudflared"
    Write-Host "then run start_bot again (or use -NoTunnel to test locally)."
    exit 1
}

$botArgs = @("-u", "run_webhook.py", "--execute", $Execute, "--account-size", "$AccountSize", "--port", "$Port")
foreach ($n in $News) { $botArgs += @("--news", $n) }
if ($Sessions) { $botArgs += @("--sessions", $Sessions) }
if ($Mt5Symbols) { $botArgs += @("--mt5-symbols", $Mt5Symbols) }
if ($Mt5Path) { $botArgs += @("--mt5-path", $Mt5Path) }
$botArgs += @("--risk-usd", "$RiskUsd", "--daily-loss-pct", "$DailyLossPct", "--total-loss-pct", "$TotalLossPct")
# Start-Process (Windows PowerShell 5.1) does not quote arguments: wrap any with spaces (e.g. -Mt5Path)
$botArgs = @($botArgs | ForEach-Object { if ($_ -match '\s') { '"' + $_ + '"' } else { $_ } })

function Start-Bot {
    Start-Process -FilePath "py" -ArgumentList $botArgs -NoNewWindow -PassThru `
        -RedirectStandardOutput "logs\webhook.log" -RedirectStandardError "logs\webhook.err.log"
}
function Start-Tunnel {
    Start-Process -FilePath $cloudflared -ArgumentList @("tunnel", "--url", "http://localhost:$Port") `
        -NoNewWindow -PassThru -RedirectStandardOutput "logs\tunnel.out.log" -RedirectStandardError "logs\tunnel.log"
}

Write-Host "orderflow webhook bot  |  mode: $Execute  |  account: $AccountSize  |  risk: `$$RiskUsd/trade  |  port: $Port" -ForegroundColor Cyan
Write-Host "secret (paste into the TradingView script input): $env:TV_WEBHOOK_SECRET"
$bot = Start-Bot
$tunnel = if ($NoTunnel) { $null } else { Start-Tunnel }
$shownUrl = ""
if ($NoTunnel) { Write-Host "local only: http://127.0.0.1:$Port/tv   (health: /health)" }

try {
    while ($true) {
        Start-Sleep -Seconds 5
        if ($bot.HasExited) {
            Write-Host "$(Get-Date -Format T)  webhook receiver stopped (exit $($bot.ExitCode)) - restarting; see logs\webhook.err.log" -ForegroundColor Yellow
            $bot = Start-Bot
        }
        if (-not $NoTunnel) {
            if ($tunnel.HasExited) {
                Write-Host "$(Get-Date -Format T)  tunnel stopped - restarting (the URL will change)" -ForegroundColor Yellow
                $tunnel = Start-Tunnel
                $shownUrl = ""
            }
            if (Test-Path "logs\tunnel.log") {
                $m = Select-String -Path "logs\tunnel.log" -Pattern "https://[a-z0-9-]+\.trycloudflare\.com" -AllMatches |
                     Select-Object -Last 1
                if ($m) {
                    $url = $m.Matches[-1].Value + "/tv"
                    if ($url -ne $shownUrl) {
                        $shownUrl = $url
                        Set-Content -Path "logs\webhook_url.txt" -Value $url
                        Write-Host ""
                        Write-Host "  TradingView webhook URL:  $url" -ForegroundColor Green
                        Write-Host "  (alert: condition = L2 script, 'Any alert() function call', Webhook URL = above)"
                        try { Set-Clipboard -Value $url; Write-Host "  copied to the clipboard - paste it into the alert (Ctrl+V)" } catch {}
                        [console]::Beep(880, 300)
                        Write-Host ""
                    }
                }
            }
        }
    }
}
finally {
    foreach ($p in @($bot, $tunnel)) {
        if ($p -and -not $p.HasExited) { Stop-Process -Id $p.Id -Force -ErrorAction SilentlyContinue }
    }
    Write-Host "stopped."
}
