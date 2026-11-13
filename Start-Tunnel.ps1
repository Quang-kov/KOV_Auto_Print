param(
    [int]$LocalPort = 8790
)

$cloudflaredPath = "C:\Program Files (x86)\cloudflared\cloudflared.exe"
if (-not (Test-Path $cloudflaredPath)) {
    Write-Error "cloudflared.exe khong ton tai tai $cloudflaredPath"
    exit 1
}

Write-Host "==========================================================" -ForegroundColor Cyan
Write-Host "🚀 KHOI TAO SECURE CLOUDFLARE TUNNEL CHO ELEVENLABS MCP" -ForegroundColor Cyan
Write-Host "   Forwarding toi cong MCP cuc bo: 127.0.0.1:$LocalPort" -ForegroundColor Yellow
Write-Host "   (Khong can tai khoan, tu dong cap chung chi HTTPS hop le)" -ForegroundColor Gray
Write-Host "==========================================================" -ForegroundColor Cyan

& $cloudflaredPath tunnel --http-host-header "localhost:$LocalPort" --url "http://127.0.0.1:$LocalPort"
