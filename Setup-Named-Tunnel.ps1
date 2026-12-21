#Requires -Version 5.1
<#
Setup-Named-Tunnel.ps1 - Cai dat Cloudflared + Named Tunnel URL CO DINH (chay 1 lan).
Yeu cau: da co tai khoan Cloudflare (mien phi) va 1 ten mien tro tren Cloudflare
(khong bat buoc neu chi dung trycloudflare; nhung URL co dinh can domain).
Neu khong co domain: script van huong dan dung quick tunnel fallback.
#>
param([string]$TunnelName = 'kov-print-support',
      [string]$CloudflaredDir = 'C:\Cloudflared')
$ErrorActionPreference='Stop'

$exe = Join-Path $CloudflaredDir 'cloudflared.exe'
if (-not (Test-Path -LiteralPath $exe)) {
    Write-Host 'Dang tai cloudflared.exe (Windows x64)...'
    New-Item -ItemType Directory -Path $CloudflaredDir -Force | Out-Null
    Invoke-WebRequest -Uri 'https://github.com/cloudflare/cloudflared/releases/latest/download/cloudflared-windows-amd64.exe' `
        -OutFile $exe -UseBasicParsing
    Write-Host ("Da tai: " + $exe)
}

Write-Host ''
Write-Host 'BUOC 1/3: Dang nhap Cloudflare (mo trinh duyet, chon domain cua ban).'
& $exe tunnel login

$credPath = Join-Path $env:USERPROFILE ('.cloudflared\' + $TunnelName + '.json')
if (Test-Path -LiteralPath $credPath) {
    Write-Host ("Tunnel '" + $TunnelName + "' da ton tai - bo qua tao moi.")
} else {
    Write-Host ("BUOC 2/3: Tao tunnel '" + $TunnelName + "'...")
    & $exe tunnel create $TunnelName
}

Write-Host 'BUOC 3/3: Ghi config.yml (URL co dinh -> localhost MCP 8790).'
$hostname = Read-Host ("Nhap hostname muon dung (vi du: print-support.tenmienban.com)")
if (-not $hostname) { throw 'Can hostname.' }
& $exe tunnel route dns $TunnelName $hostname

$configPath = Join-Path $env:USERPROFILE '.cloudflared\config.yml'
@"
tunnel: $TunnelName
credentials-file: $credPath
ingress:
  - hostname: $hostname
    service: http://127.0.0.1:8790
    originRequest:
      httpHostHeader: 127.0.0.1:8790
  - service: http_status:404
"@ | Set-Content -LiteralPath $configPath -Encoding UTF8

Write-Host ''
Write-Host 'HOAN TAT CAI DAT.' -ForegroundColor Green
Write-Host ("URL CO DINH cho ElevenLabs Webhook Tools: https://" + $hostname + "/api/tools/...") -ForegroundColor Green
Write-Host 'Moi lan khoi dong chi can chay: powershell -ExecutionPolicy Bypass -File .\Start-All.ps1' -ForegroundColor Gray
