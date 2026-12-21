#Requires -Version 5.1
<#
Start-All.ps1 - Khoi dong 1 click: Backend Executor + Named Cloudflare Tunnel URL co dinh.
Cach dung:
  1. Lan dau: cai cloudflared + login + tao tunnel (chay: powershell -File .\Setup-Named-Tunnel.ps1)
  2. Moi lan dung: powershell -ExecutionPolicy Bypass -File .\Start-All.ps1
     (them -Simulation neu chua co may in that; -CheckOnly de chi kiem tra)
#>
param(
    [switch]$Simulation,
    [switch]$CheckOnly,
    [switch]$SkipTunnel,
    [string]$TunnelName = 'kov-print-support',
    [string]$TunnelConfigPath = "$env:USERPROFILE\.cloudflared\config.yml",
    [ValidateRange(1024,65535)][int]$McpPort=8790,
    [ValidateRange(1024,65535)][int]$ApiPort=8789
)
$ErrorActionPreference='Stop'
$root=$PSScriptRoot
Set-Location -LiteralPath $root

function Get-TunnelUrl {
    param($ConfigPath, $Name)
    if (Test-Path -LiteralPath $ConfigPath) {
        foreach ($line in Get-Content -LiteralPath $ConfigPath) {
            if ($line -match '^\s*hostname:\s*(\S+)') { return $Matches[1] }
        }
    }
    $creds = Join-Path $env:USERPROFILE (".cloudflared\" + $Name + ".json")
    if (Test-Path -LiteralPath $creds) { return "$Name.cfargotunnel.com" }
    return $null
}

$tunnelUrl = Get-TunnelUrl -ConfigPath $TunnelConfigPath -Name $TunnelName

Write-Host '==========================================================' -ForegroundColor Cyan
Write-Host ' KOV PRINT SUPPORT - KHOI DONG HE THONG' -ForegroundColor Cyan
Write-Host (" Che do: " + ($(if ($Simulation) {'simulation'} else {'windows_local'}))) -ForegroundColor Yellow
if ($tunnelUrl) {
    Write-Host (" URL tunnel co dinh : https://" + $tunnelUrl) -ForegroundColor Green
    Write-Host ' (URL khong doi khi restart - khong can sua lai ElevenLabs)' -ForegroundColor Gray
} else {
    Write-Host ' CHUA CAI NAMED TUNNEL - se dung Quick Tunnel (URL doi moi lan restart).' -ForegroundColor Yellow
    Write-Host (" Chay: powershell -ExecutionPolicy Bypass -File .\Setup-Named-Tunnel.ps1") -ForegroundColor Yellow
}
Write-Host '==========================================================' -ForegroundColor Cyan

# 1) Khoi dong Executor MCP (broker + worker + MCP + REST + lab console)
$execArgs = @('-NoProfile','-ExecutionPolicy','Bypass','-File',(Join-Path $root 'Start-Executor-MCP.ps1'))
if ($Simulation) { $execArgs += '-Simulation' }
$execArgs += @('-McpPort',"$McpPort",'-ApiPort',"$ApiPort")
$execProcess = Start-Process powershell.exe -ArgumentList $execArgs -PassThru -WindowStyle Minimized
Write-Host (" Executor dang khoi dong trong cua so moi (PID " + $execProcess.Id + "), port MCP=$McpPort API=$ApiPort.") -ForegroundColor Green

# Cho /health san sang
$healthy = $false
for ($i=0; $i -lt 40; $i++) {
    Start-Sleep -Milliseconds 750
    try {
        $h = Invoke-RestMethod -Uri ("http://127.0.0.1:" + $ApiPort + "/health") -TimeoutSec 2
        if ($h.service) { $healthy = $true; break }
    } catch { }
}
if ($healthy) { Write-Host ' Executor: OK (/health tra loi).' -ForegroundColor Green }
else { Write-Host ' Canh bao: chua goi duoc /health. Xem cua so Executor de biet loi.' -ForegroundColor Yellow }

if ($CheckOnly) { exit 0 }

# 2) Tunnel
if ($SkipTunnel) { Write-Host ' Bo qua tunnel theo yeu cau.'; exit 0 }
$cloudflared = @('C:\Cloudflared\cloudflared.exe', "$env:ProgramFiles\cloudflared\cloudflared.exe",
                 "${env:ProgramFiles(x86)}\cloudflared\cloudflared.exe") |
               Where-Object { Test-Path -LiteralPath $_ } | Select-Object -First 1
if (-not $cloudflared) {
    Write-Host ' Khong tim thay cloudflared.exe. Cai theo Setup-Named-Tunnel.ps1.' -ForegroundColor Red
    exit 2
}

if ($tunnelUrl -and (Test-Path -LiteralPath $TunnelConfigPath)) {
    # Named tunnel: URL co dinh, doc tu config.yml
    Write-Host (" Dang mo NAMED TUNNEL: " + $tunnelUrl + " -> 127.0.0.1:" + $McpPort) -ForegroundColor Green
    $tunnelProcess = Start-Process -FilePath $cloudflared -ArgumentList @('tunnel','--config',"`"$TunnelConfigPath`"",'-loglevel','info') -PassThru -WindowStyle Minimized
    Write-Host (" Tunnel dang chay (PID " + $tunnelProcess.Id + "). URL cho ElevenLabs Webhook Tools: https://" + $tunnelUrl) -ForegroundColor Green
} else {
    # Fallback: quick tunnel (URL thay doi)
    Write-Host ' Dung QUICK TUNNEL tam thoi - URL se doi, can cap nhat ElevenLabs.' -ForegroundColor Yellow
    $tunnelProcess = Start-Process -FilePath $cloudflared -ArgumentList @('tunnel','--url',("http://127.0.0.1:" + $McpPort),'--http-host-header',("127.0.0.1:" + $McpPort),'-loglevel','info') -PassThru -WindowStyle Minimized
    Start-Sleep -Seconds 6
    $logFile = Join-Path $env:TEMP ('kov-tunnel-' + $tunnelProcess.Id + '.log')
    Write-Host (" Quick tunnel PID " + $tunnelProcess.Id + ". Xem log: " + $logFile) -ForegroundColor Gray
}

Write-Host ''
Write-Host ' HOAN TAT KHOI DONG.' -ForegroundColor Green
Write-Host (' Local lab console : http://127.0.0.1:' + $ApiPort + '/lab') -ForegroundColor Gray
if ($tunnelUrl) { Write-Host (' Public MCP URL    : https://' + $tunnelUrl + '/mcp') -ForegroundColor Gray }
Write-Host ' Dong cua so nay se KHONG tat executor/tunnel (chay doc lap).' -ForegroundColor Gray
